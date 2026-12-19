"""Read receiving and warehouse position for already-authorized package IDs."""
from collections import defaultdict

from sqlalchemy import and_, func, or_, select, tuple_

from app.common.persistence.material_packages import identities, packages
from app.common.persistence.models import AsnLineModel, AsnModel, MaterialModel
from app.modules.receiving.infrastructure.persistence.models import GrnLineModel, GrnModel
from app.modules.storage.infrastructure.persistence.models import (
    InventoryLocationBalanceModel, InventoryMovementHistoryModel, PutawayTaskModel, StorageLocationModel,
)
from app.modules.warehouse.infrastructure.persistence.models import WarehouseModel, WarehouseZoneModel

POSTED = {"COMPLETED", "POSTED", "GRN_POSTED", "RECEIVING_COMPLETE"}
PUTAWAY_COMPLETE = {"COMPLETED", "PUTAWAY_COMPLETED", "STORED"}
ASN_STAGES = {
    "DISPATCHED": "In transit",
    "ARRIVED": "At gate",
    "AWAITING_DOCK": "Awaiting dock",
    "DOCK_ASSIGNED": "Dock assigned",
    "OCCUPIED": "At receiving dock",
    "UNLOADING_IN_PROGRESS": "Unloading",
    "RECEIVING_IN_PROGRESS": "Receiving in progress",
    "RECEIVING_COMPLETED": "Received · awaiting GRN",
    "GRN_POSTED": "GRN posted · awaiting putaway",
    "VEHICLE_EXITED": "Vehicle exited",
}


def _position(stage, locations=(), reference=None):
    return {"stage": stage, "locations": list(dict.fromkeys(locations)), "reference": reference}


def _position_with_stages(stages, locations, reference):
    if len(stages) == 1:
        return _position(next(iter(stages)), locations, reference)
    return {**_position("Mixed stages", locations, reference), "stages": sorted(stages)}


def _receipt_position(receipt, line):
    if receipt.status in POSTED:
        stage = "GRN posted · awaiting putaway" if line.received_quantity > 0 else "GRN posted · material not received"
    else:
        stage = "Received · GRN in progress" if line.received_quantity > 0 else "Receiving in progress"
    return _position(stage, reference=receipt.grn_number)


def _task_position(tasks, locations_by_task, issued_lots):
    if not tasks:
        return None
    stages = set()
    locations = []
    for task in tasks:
        metadata = task.placement_metadata or {}
        stored = locations_by_task[task.id]
        locations.extend(stored)
        held = metadata.get("quality_hold") or task.status == "QC_HOLD"
        if stored:
            stages.add("Stored on damage hold" if held else "In warehouse")
        if task.status not in PUTAWAY_COMPLETE:
            stages.add("Damage hold · awaiting storage" if held else "Awaiting putaway")
        elif not stored:
            lot = (task.item_code, task.batch_number, task.grn_number)
            stages.add("Picked for assembly" if lot in issued_lots else "Putaway complete · no current warehouse balance")
    return _position_with_stages(stages, sorted(set(locations)), tasks[0].grn_number)


async def package_tracking(db, materials, search=""):
    """Return a package position and each registered child's position."""
    material_ids = [material.id for material in materials]
    if not material_ids:
        return {}

    # Prefer the retained material ID. Older ASN lines only recorded a code;
    # those must match the registered package's supplier as well.
    shipments = (
        select(packages.c.material_id, AsnModel.id.label("asn_id"), AsnModel.asn_number,
               AsnModel.status, AsnModel.created_at, AsnLineModel.item_code)
        .join(MaterialModel, MaterialModel.id == packages.c.material_id)
        .join(AsnModel, AsnModel.supplier_id == packages.c.supplier_id)
        .join(AsnLineModel, AsnLineModel.asn_id == AsnModel.id)
        .where(packages.c.material_id.in_(material_ids),
               or_(AsnLineModel.material_id == packages.c.material_id,
                   and_(AsnLineModel.material_id.is_(None),
                        func.upper(AsnLineModel.item_code) == func.upper(MaterialModel.material_code))))
        .distinct().subquery()
    )
    latest_shipments = {}
    for row in (await db.execute(select(shipments).where(
        shipments.c.status.not_in(["CANCELLED", "SUPERSEDED"]),
    ).order_by(shipments.c.created_at.desc(), shipments.c.asn_id))).all():
        latest_shipments.setdefault(row.material_id, row)

    child_rows = (await db.execute(select(
        identities.c.material_id, identities.c.payload, identities.c.name,
    ).where(identities.c.material_id.in_(material_ids), identities.c.kind == "CHILD")
        .order_by(identities.c.position))).all()
    children = defaultdict(dict)
    for child in child_rows:
        children[child.material_id][child.payload] = child.name

    # Repeated receipts may leave material_package_id empty on the GRN line.
    # Recover those links through the supplier-owned ASN and original line code.
    receipt_rows = (await db.execute(
        select(GrnModel, GrnLineModel, func.coalesce(GrnLineModel.material_package_id, shipments.c.material_id))
        .join(GrnLineModel, GrnLineModel.grn_id == GrnModel.id)
        .outerjoin(shipments, and_(
            GrnLineModel.material_package_id.is_(None), shipments.c.asn_id == GrnModel.asn_id,
            func.upper(shipments.c.item_code) == func.upper(GrnLineModel.item_code),
        ))
        .where(or_(GrnLineModel.material_package_id.in_(material_ids), shipments.c.material_id.is_not(None)),
               GrnModel.status.not_in(["CANCELLED", "VOID"]))
        .order_by(GrnModel.created_at.desc(), GrnModel.id)
    )).all()
    latest_receipts = {}
    task_owners = {}
    for receipt, line, material_id in receipt_rows:
        latest_receipts.setdefault(material_id, (receipt, line))
        task_owners[receipt.id, line.item_code] = (material_id, None)
        for payload in children[material_id]:
            task_owners[receipt.id, payload] = (material_id, payload)

    tasks_by_owner = defaultdict(list)
    locations_by_task = defaultdict(list)
    issued_lots = set()
    if task_owners:
        tasks = (await db.scalars(select(PutawayTaskModel).where(
            PutawayTaskModel.grn_id.in_({receipt_id for receipt_id, _ in task_owners}),
            PutawayTaskModel.status.not_in(["CANCELLED", "VOID"]),
        ).order_by(PutawayTaskModel.created_at.desc(), PutawayTaskModel.id))).all()
        task_ids = []
        completed_lots = set()
        for task in tasks:
            owner = task_owners.get((task.grn_id, task.item_code))
            if owner is not None:
                tasks_by_owner[owner].append(task)
                task_ids.append(task.id)
                if task.status in PUTAWAY_COMPLETE and task.batch_number and task.grn_number:
                    completed_lots.add((task.item_code, task.batch_number, task.grn_number))

        if task_ids:
            locations = (await db.execute(select(
                InventoryLocationBalanceModel.last_putaway_task_id, StorageLocationModel,
                WarehouseModel.warehouse_name, WarehouseZoneModel.zone_name,
            ).join(StorageLocationModel, StorageLocationModel.id == InventoryLocationBalanceModel.storage_location_id)
                .outerjoin(WarehouseModel, WarehouseModel.id == StorageLocationModel.warehouse_ref_id)
                .outerjoin(WarehouseZoneModel, WarehouseZoneModel.id == StorageLocationModel.zone_id)
                .where(InventoryLocationBalanceModel.last_putaway_task_id.in_(task_ids),
                       InventoryLocationBalanceModel.quantity > 0))).all()
            for task_id, location, warehouse_name, zone_name in locations:
                locations_by_task[task_id].append(" / ".join(filter(None, (
                    warehouse_name or location.warehouse_id, zone_name or location.zone, location.rack, location.bin,
                ))))

        if completed_lots:
            movement_lot = tuple_(InventoryMovementHistoryModel.material_code,
                                  InventoryMovementHistoryModel.batch_lot, InventoryMovementHistoryModel.grn_number)
            issued_lots = {tuple(row) for row in (await db.execute(select(*movement_lot.clauses)
                           .where(movement_lot.in_(completed_lots),
                                  InventoryMovementHistoryModel.movement_type == "TAKEAWAY",
                                  InventoryMovementHistoryModel.to_location == "ASSEMBLY"))).all()}

    result = {}
    for material in materials:
        material_id = material.id
        receipt_row = latest_receipts.get(material_id)
        if receipt_row:
            receipt, line = receipt_row
            base = _receipt_position(receipt, line)
            damage = {entry.get("qr_payload") for entry in (line.rejected_sub_materials or [])}
        else:
            shipment = latest_shipments.get(material_id)
            base = (_position(ASN_STAGES.get(shipment.status, "ASN created"), reference=shipment.asn_number)
                    if shipment else _position("Registered · awaiting shipment"))
            damage = set()
        parent = _task_position(tasks_by_owner[material_id, None], locations_by_task, issued_lots)
        components = {}
        for payload in children[material_id]:
            component = _task_position(tasks_by_owner[material_id, payload], locations_by_task, issued_lots)
            components[payload] = component or (
                _position("Damage reported", reference=base["reference"]) if payload in damage else parent or base
            )

        # Exact Child QR takes precedence over package-level text matches.
        matches = [components[search]] if search in components else []
        if search and not matches and search.casefold() not in f"{material.material_code} {material.material_name}".casefold():
            matches = [components[payload] for payload, name in children[material_id].items()
                       if search.casefold() in name.casefold()]
        positions = matches or list(components.values()) or [parent or base]
        stages = {stage for position in positions for stage in position.get("stages", [position["stage"]])}
        result[material_id] = (_position_with_stages(
            stages,
            sorted({location for position in positions for location in position["locations"]}),
            next((position["reference"] for position in positions if position["reference"]), None),
        ), components)
    return result
