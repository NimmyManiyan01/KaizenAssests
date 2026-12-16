"""DG/AE requisition options backed by registered Child QRs and rack balances."""
from collections import defaultdict
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select

from app.common.persistence.material_packages import bom, catalogue, identities, packages, templates
from app.common.persistence.models import MaterialModel
from app.modules.storage.infrastructure.persistence.models import InventoryLocationBalanceModel, StorageLocationModel


async def request_components(db, package_type, selected_codes=None):
    template = (await db.execute(select(templates.c.name, templates.c.provisional).where(
        templates.c.code == package_type,
    ))).one_or_none()
    if template is None:
        raise HTTPException(422, "Select a configured DG or AE template.")

    query = (select(identities.c.payload, identities.c.name, identities.c.component_id,
                    identities.c.quantity, identities.c.uom, MaterialModel.material_code.label("package_code"))
             .join(packages, packages.c.material_id == identities.c.material_id)
             .join(MaterialModel, MaterialModel.id == packages.c.material_id)
             .where(packages.c.template_code == package_type, identities.c.kind == "CHILD",
                    func.upper(MaterialModel.status) == "ACTIVE")
             .order_by(MaterialModel.material_code, identities.c.position))
    if selected_codes is not None:
        query = query.where(identities.c.payload.in_(selected_codes))
    children = (await db.execute(query)).mappings().all()
    availability = defaultdict(dict)
    if children:
        balance = InventoryLocationBalanceModel
        available_rows = (await db.execute(select(balance.material_code, balance.warehouse_id, func.sum(balance.available_quantity))
            .join(StorageLocationModel, StorageLocationModel.id == balance.storage_location_id)
            .where(balance.material_code.in_([child["payload"] for child in children]),
                   balance.available_quantity > 0, StorageLocationModel.active.is_(True))
            .group_by(balance.material_code, balance.warehouse_id))).all()
        for code, warehouse_id, quantity in available_rows:
            availability[code][warehouse_id] = quantity

    options = []
    for child in children:
        by_warehouse = availability[child["payload"]]
        options.append({
            "code": child["payload"], "name": child["name"], "component_id": child["component_id"],
            "quantity": child["quantity"], "uom": child["uom"], "package_code": child["package_code"],
            "available_quantity": max(by_warehouse.values(), default=Decimal("0")),
            "warehouse_ids": {warehouse for warehouse, quantity in by_warehouse.items() if quantity >= child["quantity"]},
        })

    if selected_codes is not None:
        return template, options
    standard = (await db.execute(select(catalogue.c.id, catalogue.c.name, bom.c.quantity, bom.c.uom)
        .join(bom, bom.c.component_id == catalogue.c.id).where(bom.c.template_code == package_type)
        .order_by(catalogue.c.id))).all()
    groups = {row.id: {"key": str(row.id), "name": row.name, "quantity": row.quantity, "uom": row.uom, "options": []}
              for row in standard}
    for option in options:
        key = option["component_id"] if option["component_id"] in groups else option["code"]
        group = groups.setdefault(key, {
            "key": str(key), "name": option["name"], "quantity": option["quantity"], "uom": option["uom"], "options": [],
        })
        group["options"].append({field: option[field] for field in (
            "code", "package_code", "quantity", "uom", "available_quantity",
        )})

    return {"product_code": package_type, "product_name": template.name, "provisional": template.provisional,
            "components": list(groups.values())}
