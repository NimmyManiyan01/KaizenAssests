"""Receipt QC regression coverage on rollback-only local PostgreSQL fixtures."""
from datetime import date, datetime, timezone
from base64 import b64encode
from io import BytesIO
import os
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.material_identity import qr_fingerprint
from app.common.persistence.material_packages import identities, packages
from app.common.persistence.models import (
    AsnModel, MaterialIssueModel, MaterialModel, MaterialRequestModel, MaterialStockModel,
    PickTaskModel, SupplierModel, supplier_material_link,
)
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.modules.assembly.infrastructure.api.preassembly_qc import inspections
from app.modules.assembly.infrastructure.api.router import router
from app.modules.assembly.infrastructure.persistence.models import AssemblyMaterialReceiptModel, AssemblyOrderModel
from app.modules.receiving.infrastructure.persistence.models import GrnBatchModel, GrnLineModel, GrnModel
from app.modules.storage.infrastructure.persistence.models import (
    InventoryLocationBalanceModel, InventoryMovementHistoryModel, PutawayTaskModel, StorageLocationModel,
)
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.security.dependencies import CurrentUser, get_current_user


@pytest.mark.asyncio
async def test_preassembly_qc_lifecycle():
    if os.getenv("WAREHUB_PREASSEMBLY_LOCAL_TEST") != "1":
        pytest.skip("Opt in to rollback-only tests on the migrated local ams_business database.")
    settings = get_settings()
    url = make_url(settings.database_url)
    assert settings.environment == "local"
    assert (url.host, url.port, url.database) == ("127.0.0.1", 5432, "ams_business")
    engine = create_async_engine(settings.database_url)
    marker = uuid4().hex[:10]
    unit = f"UNIT-{marker.upper()}"
    parent = f"ORIGINAL-PARENT-{marker}"
    child = f"CHILD-{marker}"
    image = BytesIO()
    Image.new("RGB", (4, 4)).save(image, format="PNG")
    photo = "data:image/png;base64," + b64encode(image.getvalue()).decode("ascii")
    try:
        async with engine.connect() as conn:
            assert tuple((await conn.execute(text(
                "select current_database(), host(inet_server_addr()), inet_server_port()"
            ))).one()) == ("ams_business", "127.0.0.1", 5432)
            await conn.rollback()
            transaction = await conn.begin()
            try:
                factory = async_sessionmaker(conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
                async with factory() as db:
                    account = UserAccountModel(username=marker, employee_id=marker, email=f"{marker}@example.test",
                                               full_name="Fixture Engineer", password_hash="unused", status="ACTIVE",
                                               role="SITE_ENGINEER", applications=["WMS"], page_permissions={})
                    material = MaterialModel(material_code=f"DG-{marker}", material_name="Fixture DG", category="DG", base_uom="SET")
                    supplier = SupplierModel(supplier_name=marker, registered_company_name=marker,
                                             supplier_code=marker, status="Active", vendor_type="SUPPLIER", industry="GENERAL", gstin=marker)
                    req = MaterialRequestModel(request_number=f"REQ-{marker}", department="Assembly",
                                               warehouse_id="WH-01", requested_by=marker, required_date=date.today(),
                                               assembly_unit_code=unit, status="APPROVED")
                    db.add_all([account, material, supplier, req])
                    await db.flush()
                    await db.execute(supplier_material_link.insert().values(supplier_id=supplier.id, material_id=material.id))
                    await db.execute(packages.insert().values(material_id=material.id, supplier_id=supplier.id,
                                                              template_code="DG", original_image=b"fixture", image_type="image/png"))
                    child_id = uuid4()
                    await db.execute(identities.insert().values(id=uuid4(), material_id=material.id,
                                     payload=parent, payload_hash=qr_fingerprint(parent), kind="PARENT", position=0))
                    await db.execute(identities.insert().values(id=child_id, material_id=material.id,
                                     payload=child, payload_hash=qr_fingerprint(child), kind="CHILD",
                                     name="Cable", uom="PCS", quantity=3, tracking="BATCH", position=1))
                    asn = AsnModel(asn_number=f"ASN-{marker}", supplier_id=supplier.id, warehouse_id="WH-01", status="ARRIVED")
                    db.add(asn)
                    await db.flush()
                    grn = GrnModel(grn_number=f"GRN-{marker}", asn_id=asn.id, asn_number=asn.asn_number,
                                   warehouse_id="WH-01", supplier_name=marker, status="COMPLETED")
                    db.add(grn)
                    await db.flush()
                    grn_line = GrnLineModel(grn_id=grn.id, item_code=material.material_code, uom="SET",
                                            ordered_quantity=1, received_quantity=1, good_quantity=1, damaged_quantity=0,
                                            balance_quantity=0, material_package_id=material.id)
                    location = StorageLocationModel(location_code=f"BIN-{marker}", warehouse_id="WH-01",
                                                    zone=marker, rack=marker, bin=marker, capacity=1, occupied_quantity=1)
                    lot = f"LOT-{marker}"
                    putaway = PutawayTaskModel(task_number=f"PUT-{marker}", grn_id=grn.id, batch_number=lot,
                                               item_code=material.material_code, material_name=material.material_name,
                                               quantity=1, uom="SET", warehouse_id="WH-01", status="COMPLETED",
                                               created_by=marker, created_at=datetime.now(timezone.utc))
                    line = dict(material_code=material.material_code, material_name=material.material_name,
                                required_quantity=1, requested_quantity=1, picked_quantity=0, uom="SET")
                    task = PickTaskModel(task_number=f"PICK-{marker}", department="Assembly", request_id=req.id,
                                         request_number=req.request_number, warehouse_id="WH-01", items=[line], status="PENDING",
                                         assigned_to="warehouse-fixture", created_by="warehouse-fixture", destination="ASSEMBLY_STAGING")
                    db.add_all([grn_line, location, putaway, task])
                    await db.flush()
                    db.add_all([
                        GrnBatchModel(grn_line_id=grn_line.id, batch_number=lot, batch_quantity=1, created_by=marker),
                        MaterialStockModel(material_id=material.id, material_code=material.material_code, warehouse_id="WH-01",
                                           on_hand_quantity=1, available_quantity=1, uom="SET"),
                        InventoryLocationBalanceModel(material_code=material.material_code, material_name=material.material_name,
                                                      batch_number=lot, warehouse_id="WH-01", quantity=1, available_quantity=1,
                                                      uom="SET", storage_location_id=location.id, last_putaway_task_id=putaway.id,
                                                      last_grn_number=grn.grn_number, updated_at=datetime.now(timezone.utc)),
                    ])
                    order = AssemblyOrderModel(order_number=f"ASM-{marker}", material_request_id=req.id,
                                               pick_task_id=task.id, request_number=req.request_number,
                                               assembly_unit_code=unit, product_name="DG", created_by=marker,
                                               items=[line], status="APPROVED")
                    db.add(order)
                    await db.commit()

                actor = CurrentUser(marker, marker, ["ASSEMBLY"], [],
                    {"account_role": "SITE_ENGINEER", "assigned_assembly_unit_codes": [unit]},
                    staff_account_id=str(account.id))

                class FixtureUow(UnitOfWork):
                    async def __aenter__(self):
                        self.session = factory()
                        return self

                app = FastAPI()
                app.include_router(router)
                app.dependency_overrides[get_current_user] = lambda: actor
                app.dependency_overrides[get_uow] = FixtureUow
                root = f"/api/v1/assembly/material-requests/{req.id}"
                start = f"/api/v1/assembly/orders/{order.id}/start-production"
                line_result = {"key": str(child_id), "accepted": 3, "damaged": 0, "rejected": 0, "missing": 0, "scanned_qr": child}

                def payload(*, exceptions=False, **changes):
                    return {"submission_id": str(uuid4()), "exceptions": exceptions, "components": [{**line_result, **changes}]}

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    actor.roles[:] = ["WAREHOUSE"]
                    picked = await client.post(f"/api/v1/assembly/material-requests/picking-tasks/{task.id}/complete",
                                               json={"material_scan": parent, "zone_scan": location.location_code, "quantity": 1})
                    assert picked.status_code == 200, picked.text
                    actor.roles[:] = ["ASSEMBLY"]
                    view = await client.get(root + "/receipt-inspection")
                    assert view.status_code == 200, view.text
                    assert view.json()["components"][0]["parent_qr"] == parent
                    assert (await client.post(start)).status_code == 409
                    assert (await client.post(root + "/confirm-receipt", json=payload(accepted=0))).status_code == 422
                    assert (await client.post(root + "/confirm-receipt", json=payload(scanned_qr="other-package"))).status_code == 422
                    assert (await client.post(root + "/confirm-receipt", json=payload(accepted=4))).status_code == 422

                    bad = payload(exceptions=True, accepted=1, damaged=1, missing=1, remarks="Damaged and short", photo=photo)
                    invalid = {**bad, "components": [{**bad["components"][0], "remarks": "", "photo": None}]}
                    assert (await client.post(root + "/confirm-receipt", json=invalid)).status_code == 422
                    result = await client.post(root + "/confirm-receipt", json=bad)
                    assert result.status_code == 200, result.text
                    assert result.json()["status"] == "EXCEPTIONS"
                    assert (await client.post(start)).status_code == 409
                    blocked = await client.post(f"/api/v1/assembly/orders/{order.id}/material-consumption", json={
                        "material_code": material.material_code, "material_qr": child, "grn_batch_id": str(uuid4()),
                        "actual_consumed": 1, "uom": "PCS", "idempotency_key": marker,
                    })
                    assert blocked.status_code == 409, blocked.text
                    evidence = root + f"/receipt-inspection/{bad['submission_id']}/evidence/0"
                    assert (await client.get(evidence)).headers["content-type"] == "image/png"
                    for role in ("WAREHOUSE", "HEAD_ADMIN"):
                        actor.roles[:] = [role]
                        monitor = await client.get("/api/v1/assembly/receipt-inspections/exceptions")
                        assert monitor.status_code == 200, monitor.text
                        assert any(row["request_id"] == str(req.id) for row in monitor.json())
                        assert (await client.get(evidence)).status_code == 200
                    actor.roles[:] = ["ASSEMBLY"]
                    async with factory() as db:
                        assert await db.scalar(select(func.count()).select_from(AssemblyMaterialReceiptModel)
                                               .where(AssemblyMaterialReceiptModel.assembly_order_id == order.id)) == 0

                    actor.raw_claims["assigned_assembly_unit_codes"] = []
                    assert (await client.get(evidence)).status_code == 404
                    assert (await client.post(root + "/confirm-receipt", json=payload())).status_code == 404
                    actor.raw_claims.update(account_role="SITE_MANAGER")
                    actor.roles[:] = ["ASSEMBLY_MANAGER"]
                    assert (await client.get(root + "/receipt-inspection")).status_code == 200
                    assert (await client.post(root + "/confirm-receipt", json=payload())).status_code == 403
                    actor.raw_claims.update(account_role="SITE_ENGINEER", assigned_assembly_unit_codes=[unit])
                    actor.roles[:] = ["ASSEMBLY"]
                    passed = payload()
                    receipt = await client.post(root + "/confirm-receipt", json=passed)
                    assert receipt.status_code == 200, receipt.text
                    assert (await client.post(root + "/confirm-receipt", json=passed)).status_code == 200
                    view = await client.get(root + "/receipt-inspection")
                    assert [entry["status"] for entry in view.json()["history"]] == ["PASSED", "EXCEPTIONS"]
                    production = await client.post(start)
                    assert production.status_code == 200, production.text
                    completed = await client.post(f"/api/v1/assembly/orders/{order.id}/complete-production",
                                                  json={"produced_quantity": 1})
                    assert completed.status_code == 200, completed.text
                    final_qc = await client.get("/api/v1/assembly/quality/inspections")
                    assert final_qc.status_code == 200, final_qc.text
                    assert any(row["order_id"] == str(order.id) for row in final_qc.json())
                    inspected = await client.post("/api/v1/assembly/quality/inspect", json={
                        "order_id": str(order.id), "passed_quantity": 1, "inspector_name": "Fixture Engineer",
                        "authorized_person_confirmed": True,
                    })
                    assert inspected.status_code == 200, inspected.text

                async with factory() as db:
                    assert await db.scalar(select(func.count()).select_from(inspections).where(inspections.c.order_id == order.id)) == 2
                    assert await db.scalar(select(func.count()).select_from(AssemblyMaterialReceiptModel)
                                           .where(AssemblyMaterialReceiptModel.assembly_order_id == order.id)) == 1
                    assert await db.scalar(select(identities.c.payload).where(identities.c.id == child_id)) == child
                    assert await db.scalar(select(func.count()).select_from(MaterialIssueModel)
                                           .where(MaterialIssueModel.request_id == req.id)) == 1
                    assert await db.scalar(select(func.count()).select_from(InventoryMovementHistoryModel)
                                           .where(InventoryMovementHistoryModel.material_code == material.material_code)) == 1
                    assert await db.scalar(select(MaterialStockModel.on_hand_quantity)
                                           .where(MaterialStockModel.material_id == material.id)) == 0
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
