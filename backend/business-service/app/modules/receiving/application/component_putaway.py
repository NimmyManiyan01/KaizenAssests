"""Expand physically received packages into component putaway work."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.common.persistence.material_packages import identities
from app.modules.storage.infrastructure.persistence.models import (
    PutawayLocationAssignmentModel, PutawayMovementModel, PutawayTaskModel,
)

QC_HOLD = "QC_HOLD"


async def sync_component_putaways(
    session, grn, line, accepted, posted_by, warehouse_id, *,
    package_id=None, warehouse_ref_id=None, assigned_to=None, assigned_by=None, assigned_at=None,
):
    package_id = package_id or line.material_package_id
    if not package_id or Decimal(str(line.received_quantity or 0)) <= 0:
        return False
    children = (await session.execute(select(identities).where(
        identities.c.material_id == package_id,
        identities.c.kind == "CHILD",
    ).order_by(identities.c.position))).mappings().all()
    if not children:
        raise ValueError(f"No registered Child QRs exist for {line.item_code}.")

    existing = (await session.scalars(select(PutawayTaskModel).where(
        PutawayTaskModel.grn_id == grn.id,
        PutawayTaskModel.item_code.in_([line.item_code, *(child["payload"] for child in children)]),
    ).with_for_update())).all()
    by_code = {task.item_code: task for task in existing}
    parent_tasks = [task for task in existing if task.item_code == line.item_code and task.status not in {"CANCELLED", "VOID"}]
    if parent_tasks:
        parent_ids = [task.id for task in parent_tasks]
        has_movement = await session.scalar(select(PutawayMovementModel.id).where(
            PutawayMovementModel.putaway_task_id.in_(parent_ids),
        ).limit(1))
        has_assignment = await session.scalar(select(PutawayLocationAssignmentModel.id).where(
            PutawayLocationAssignmentModel.putaway_task_id.in_(parent_ids),
        ).limit(1))
        if has_movement or has_assignment or any(
            task.destination_bin_id or task.status in {
                "IN_PROGRESS", "COMPLETED", "PUTAWAY_COMPLETED", "STORED", "PARTIALLY_COMPLETED",
            }
            for task in parent_tasks
        ):
            raise ValueError("The existing package putaway has warehouse activity. Reconcile it before splitting it into components.")
        for task in parent_tasks:
            task.status = "CANCELLED"

    damaged = {entry.get("qr_payload"): entry for entry in (line.rejected_sub_materials or [])}
    now = datetime.now(timezone.utc)
    for child in children:
        code = child["payload"]
        if len(code) > 64:
            raise ValueError("The registered Child QR exceeds the supported warehouse material code length.")
        if code in by_code:
            continue
        finding = damaged.get(code)
        held = accepted < 1 or finding is not None
        session.add(PutawayTaskModel(
            task_number=f"PT-{now:%Y%m%d}-{uuid.uuid4().hex[:12].upper()}",
            grn_id=grn.id,
            grn_number=grn.grn_number,
            item_code=code,
            material_name=child["name"],
            material_category=line.material_category,
            quantity=child["quantity"],
            uom=child["uom"],
            # Internal stock lot groups putaway movements by receipt. The
            # operator scans the original Child QR, never a new batch label.
            batch_number=f"{grn.grn_number}+{child['position']:04}",
            warehouse_id=warehouse_id,
            source_location=f"RECEIVING_DOCK_{grn.dock_number}" if grn.dock_number else "RECEIVING_DOCK",
            destination_warehouse_ref_id=warehouse_ref_id,
            assigned_to=assigned_to,
            assigned_by=assigned_by or posted_by,
            assigned_at=assigned_at or now,
            status=QC_HOLD if held else "PUTAWAY_PENDING",
            created_by=posted_by,
            created_at=now,
            placement_metadata={
                "package_child_qr_id": str(child["id"]),
                "package_material_id": str(package_id),
                "package_material_code": line.item_code,
                "grn_line_id": str(line.id),
                "quality_hold": held,
                "hold_reason": (finding or {}).get("remark") or ("Parent package did not pass receiving QC." if held else None),
            },
        ))
    return True
