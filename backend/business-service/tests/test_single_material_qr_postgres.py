"""Exercise the migrated material identity lifecycle with PostgreSQL fixtures rolled back."""
import os
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.material_identity import qr_fingerprint
from app.common.persistence.material_packages import identities, packages
from app.common.persistence.models import AsnLineModel, AsnModel, MaterialModel, MaterialStockModel, SupplierModel, supplier_material_link
from app.common.business_time import ist_today
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.modules.gate.infrastructure.api.router import preview_router, router as gate_router
from app.modules.receiving.infrastructure.api.router import router as grn_router
from app.modules.receiving.infrastructure.persistence.models import (
    GrnBatchQrModel, GrnDamageLotModel, GrnDamageQrModel, GrnDocumentModel, GrnLineModel, GrnModel,
    InventoryReceiptPostingModel,
)
from app.modules.receiving.infrastructure.persistence.repository_impl import SqlAlchemyGrnRepository
from app.modules.storage.infrastructure.api.inventory_router import inventory_router
from app.modules.storage.infrastructure.api.router import router as storage_router
from app.modules.storage.infrastructure.persistence.models import InventoryMovementHistoryModel, PutawayMovementModel, PutawayTaskModel
from app.modules.warehouse.infrastructure.api.location_router import zone_router
from app.modules.warehouse.infrastructure.persistence.models import WarehouseModel, WarehouseZoneModel
from app.security.dependencies import CurrentUser, get_current_user


@pytest.mark.asyncio
async def test_package_cannot_be_shipped_or_admitted_twice():
    if os.getenv("WAREHUB_SINGLE_QR_LOCAL_TEST") != "1":
        pytest.skip("Opt in to the rollback-only test on local ams_business")
    settings = get_settings()
    target = make_url(settings.database_url)
    assert settings.environment == "local"
    assert (target.host, target.port or 5432, target.database) == ("127.0.0.1", 5432, "ams_business")
    engine = create_async_engine(settings.database_url)
    marker = uuid4().hex[:10].upper()
    plate_suffix = f"{uuid4().int % 9000 + 1000:04}"
    first_vehicle = {"id": "first", "vehicle_number": f"KA01AB{plate_suffix}", "driver_name": "Test Driver", "driver_contact": "9876543210"}
    second_vehicle = {**first_vehicle, "id": "second", "vehicle_number": f"KA02AB{plate_suffix}"}
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                factory = async_sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
                async with factory() as db:
                    supplier = SupplierModel(
                        supplier_name=marker, registered_company_name=marker, supplier_code=marker,
                        status="Active", vendor_type="SUPPLIER", industry="GENERAL", gstin=marker,
                    )
                    first, second = (
                        MaterialModel(material_code=f"{kind}-{marker}", material_name=f"Fixture {kind}", category=kind, base_uom="SET")
                        for kind in ("DG", "AE")
                    )
                    db.add_all([supplier, first, second])
                    await db.flush()
                    for material in (first, second):
                        await db.execute(supplier_material_link.insert().values(supplier_id=supplier.id, material_id=material.id))
                        await db.execute(packages.insert().values(
                            material_id=material.id, supplier_id=supplier.id, template_code=material.category,
                            original_image=b"fixture", image_type="image/png",
                        ))
                    await db.commit()

                async def auth(request: Request):
                    role = request.headers.get("x-fixture-role", "SUPPLIER")
                    return CurrentUser(subject=marker, username=marker, roles=[role],
                                       permissions=["gate:write"], raw_claims={"supplier_id": str(supplier.id)})

                async def session():
                    async with factory() as db:
                        uow = UnitOfWork()
                        uow.session = db
                        yield uow
                        await db.commit()

                def line(material, vehicle_id):
                    return {"material_id": str(material.id), "item_code": material.material_code,
                            "material_name": material.material_name, "shipped_quantity": 1,
                            "uom": "SET", "carrying_vehicle_id": vehicle_id}

                app = FastAPI()
                app.include_router(preview_router)
                app.include_router(gate_router)
                app.dependency_overrides[get_current_user] = auth
                app.dependency_overrides[get_uow] = session
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    asns = "/api/gate/asns"
                    materials = "/api/gate/materials?asn_available=true"
                    payload = {
                        "expected_arrival_at": ist_today().isoformat(), "client_request_id": str(uuid4()),
                        "logistics": [{"type": "transport_assignment", "vehicles": [first_vehicle, second_vehicle]}],
                        "lines": [line(first, "first"), line(second, "second")],
                    }
                    available = await client.get(materials)
                    assert available.status_code == 200, available.text
                    assert {row["code"] for row in available.json()} == {first.material_code, second.material_code}
                    duplicated = await client.post(asns, json={**payload, "lines": [line(first, "first"), line(first, "second")]})
                    assert duplicated.status_code == 422, duplicated.text
                    created = await client.post(asns, json=payload)
                    assert created.status_code == 201, created.text
                    ref = created.json()["asn_number"]
                    assert (await client.post(asns, json=payload)).json()["asn_number"] == ref
                    assert (await client.get(materials)).json() == []
                    own = await client.get(materials, params={"editing_asn": ref})
                    assert len(own.json()) == 2
                    conflict = await client.post(asns, json={**payload, "client_request_id": str(uuid4())})
                    assert conflict.status_code == 409 and ref in conflict.text

                    async with factory() as db:
                        # Simulate a duplicate ASN created before package allocation was enforced.
                        historical = AsnModel(asn_number=f"OLD-{marker}", supplier_id=supplier.id, status="SUBMITTED",
                                              vehicle_number=f"KA03AB{plate_suffix}", driver_name="Test Driver")
                        historical.lines.append(AsnLineModel(material_id=first.id, item_code=first.material_code, shipped_quantity=1))
                        db.add(historical)
                        await db.commit()

                    async def admit(reference, vehicle):
                        return await client.post("/api/gate-entries", headers={"x-fixture-role": "GATE_SECURITY"},
                                                 json={"asn_reference": reference, "vehicle_plate": vehicle})

                    assert (await admit(historical.asn_number, historical.vehicle_number)).status_code == 409
                    for vehicle in (first_vehicle, second_vehicle):
                        arrived = await admit(ref, vehicle["vehicle_number"])
                        assert arrived.status_code == 201, arrived.text
                        assert (await admit(ref, vehicle["vehicle_number"])).status_code == 409

                    async with factory() as db:
                        asn_id = UUID(created.json()["id"])
                        posted, repeated = (
                            GrnModel(grn_number=f"{prefix}-{marker}", asn_id=asn_id, asn_number=ref,
                                     warehouse_id="FIXTURE", supplier_name=marker, status="PARTIALLY_COMPLETED")
                            for prefix in ("GRN", "GRN-REPEAT")
                        )
                        for receipt in (posted, repeated):
                            receipt.lines.append(GrnLineModel(
                                item_code=first.material_code, uom="SET", ordered_quantity=1,
                                received_quantity=1, good_quantity=1, damaged_quantity=0, balance_quantity=0,
                            ))
                            db.add(receipt)
                        await db.flush()
                        repository = SqlAlchemyGrnRepository(db)
                        assert await repository.bind_registered_packages(posted) == {posted.lines[0].id: first.id}
                        await db.flush()
                        with pytest.raises(ValueError, match=posted.grn_number):
                            await repository.bind_registered_packages(repeated)
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_registered_receipt_qc_and_putaway_reuse_initial_labels():
    if os.getenv("WAREHUB_SINGLE_QR_LOCAL_TEST") != "1":
        pytest.skip("Opt in to the rollback-only test on the migrated local ams_business database")
    settings = get_settings()
    target = make_url(settings.database_url)
    assert settings.environment == "local"
    assert (target.host, target.port or 5432, target.database) == ("127.0.0.1", 5432, "ams_business")
    engine = create_async_engine(settings.database_url)
    marker = uuid4().hex[:10].upper()
    code = f"QR-FIXTURE-{marker}"
    parent = "  fixture:original:" + marker + "  "
    child = code + "-SM-001"

    async def auth(request: Request):
        role = request.headers.get("x-fixture-role")
        if role not in ("ADMIN", "GRN", "GATE_SECURITY"):
            raise HTTPException(401, "Fixture requires an authorized role")
        return CurrentUser(subject="qr-fixture", username="qr-fixture", roles=[role],
                           permissions=[], raw_claims={})

    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                factory = async_sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
                async with factory() as db:
                    assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "20261214_single_material_qr"
                    warehouse = await db.scalar(select(WarehouseModel).limit(1))
                    if warehouse is None:
                        warehouse = WarehouseModel(warehouse_code=code, warehouse_name="Fixture Warehouse", warehouse_id=code)
                        db.add(warehouse)
                    supplier = SupplierModel(
                        supplier_name=code, registered_company_name=code, supplier_code=code, status="Active",
                        vendor_type="SUPPLIER", industry="GENERAL", gstin=code,
                    )
                    material = MaterialModel(material_code=code, material_name="Fixture DG", category="DG", base_uom="SET")
                    db.add_all([supplier, material])
                    await db.flush()
                    zone = WarehouseZoneModel(warehouse_ref_id=warehouse.id, zone_code=code, zone_name="Fixture Zone")
                    asn = AsnModel(asn_number=code, supplier_id=supplier.id, status="ARRIVED", warehouse_id=warehouse.warehouse_id)
                    await db.execute(supplier_material_link.insert().values(supplier_id=supplier.id, material_id=material.id))
                    await db.execute(packages.insert().values(material_id=material.id, supplier_id=supplier.id,
                        template_code="DG", original_image=b"fixture", image_type="image/png"))
                    child_id = uuid4()
                    await db.execute(identities.insert().values(id=uuid4(), material_id=material.id, payload=parent,
                        payload_hash=qr_fingerprint(parent), kind="PARENT", position=0))
                    await db.execute(identities.insert().values(id=child_id, material_id=material.id, payload=child,
                        payload_hash=qr_fingerprint(child), kind="CHILD", position=1,
                        name="Radiator", uom="PCS", quantity=1, tracking="INDIVIDUAL"))
                    db.add_all([zone, asn])
                    await db.flush()
                    db.add(AsnLineModel(asn_id=asn.id, material_id=material.id, item_code=code, shipped_quantity=1))
                    receipt = GrnModel(grn_number=f"GRN-{marker}", asn_id=asn.id, asn_number=asn.asn_number,
                        warehouse_id=warehouse.warehouse_id, supplier_name=code, status="PARTIALLY_COMPLETED")
                    duplicate = GrnModel(grn_number=f"GRN-DUP-{marker}", asn_id=asn.id, asn_number=asn.asn_number,
                        warehouse_id=warehouse.warehouse_id, supplier_name=code, status="PARTIALLY_COMPLETED")
                    db.add_all([receipt, duplicate])
                    await db.flush()
                    line = GrnLineModel(grn_id=receipt.id, item_code=code, material_name="Fixture DG", uom="SET",
                        ordered_quantity=1, received_quantity=1, good_quantity=1, damaged_quantity=0, balance_quantity=0)
                    damaged = GrnLineModel(grn_id=receipt.id, item_code=code+"-LEGACY", material_name="Fixture damaged stock",
                        uom="PCS", ordered_quantity=1, received_quantity=1, good_quantity=0, damaged_quantity=0, balance_quantity=0)
                    db.add_all([line, damaged, GrnLineModel(grn_id=duplicate.id, item_code=code, uom="SET",
                        ordered_quantity=1, received_quantity=1, good_quantity=1, damaged_quantity=0, balance_quantity=0)])
                    for grn in (receipt, duplicate):
                        db.add(GrnDocumentModel(grn_id=grn.id, document_type="ASN COPY", file_name="fixture.pdf",
                                               file_path="/fixture/receipt", uploaded_by="fixture"))
                    await db.commit()

                async def session():
                    async with factory() as db:
                        uow = UnitOfWork()
                        uow.session = db
                        yield uow
                        await db.commit()

                app = FastAPI()
                app.include_router(grn_router)
                app.include_router(storage_router)
                app.include_router(inventory_router)
                app.include_router(zone_router)
                app.dependency_overrides[get_current_user] = auth
                app.dependency_overrides[get_uow] = session
                gate, grn, admin = ({"x-fixture-role": role} for role in ("GATE_SECURITY", "GRN", "ADMIN"))
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    receiving = "/api/receiving/grn"
                    storage = "/api/storage/putaway-tasks"
                    qc = f"{receiving}/{receipt.id}/quality"
                    quality = {"lines": [
                        {"grn_line_id": str(line.id), "quality_result": "ACCEPTED", "accepted_quantity": 1,
                         "damaged_quantity": 0},
                        {"grn_line_id": str(damaged.id), "quality_result": "DAMAGED", "accepted_quantity": 0,
                         "damaged_quantity": 1, "damage_reason": "Fixture"},
                    ]}
                    assert (await client.post(qc, json=quality, headers=gate)).status_code == 403
                    updated = await client.post(qc, json=quality, headers=grn)
                    assert updated.status_code == 200, updated.text
                    batches_path = f"{receiving}/lines/{line.id}/batches"
                    batch_response = await client.post(batches_path, headers=grn, json=[{"batch_quantity": 1}])
                    assert batch_response.status_code == 200, batch_response.text
                    batch = batch_response.json()[0]
                    assert batch["qr"] is None
                    retry_batch = (await client.post(batches_path, headers=grn, json=[{"batch_quantity": 1}])).json()[0]
                    assert retry_batch["batch"]["batchId"] == batch["batch"]["batchId"] and retry_batch["qr"] is None
                    complete = await client.post(f"{receiving}/{receipt.id}/complete", headers=grn, json={})
                    assert complete.status_code == 200, complete.text
                    assert (await client.post(f"{receiving}/{receipt.id}/complete", headers=grn, json={})).status_code == 200
                    repeated_receipt = await client.post(
                        f"{receiving}/{duplicate.id}/complete", headers=grn, json={}
                    )
                    assert repeated_receipt.status_code == 409, repeated_receipt.text
                    assert receipt.grn_number in repeated_receipt.json()["detail"]
                    labels = await client.get(f"{receiving}/{receipt.id}/material-labels", headers=grn)
                    assert [entry["payload"] for entry in labels.json()] == [child]
                    for payload in (parent, child):
                        scanned = await client.get(receiving + "/qr-lookup", params={"code": payload}, headers=grn)
                        assert scanned.json()["parentQr"] == parent
                        assert scanned.json()["childQrs"] == [child]

                    async with factory() as db:
                        task = await db.scalar(select(PutawayTaskModel).where(PutawayTaskModel.grn_id == receipt.id))
                        assert task.batch_number == batch["batch"]["batchNumber"]
                        # Existing historical labels still return their exact saved payload.
                        historical = GrnBatchQrModel(batch_id=UUID(batch["batch"]["batchId"]), item_code=code,
                            qr_payload="Historical label " + marker, qr_code=code + "-OLD")
                        db.add(historical)
                        await db.commit()

                    labels = await client.get(f"{receiving}/{receipt.id}/material-labels", headers=grn)
                    assert {entry["payload"] for entry in labels.json()} == {child, historical.qr_payload}
                    fake = await client.post(storage + "/resolve-grn-qr", headers=admin, json={"qr_code": historical.qr_code})
                    assert fake.status_code == 422
                    matched = await client.post(storage + "/resolve-grn-qr", headers=admin, json={"qr_code": child})
                    assert matched.status_code == 200, matched.text
                    assert matched.json()["material_package_qr_id"] == str(child_id)
                    wrong_batch = await client.post(storage + "/resolve-grn-qr", headers=admin,
                                                    json={"qr_code": child, "batch_number": "OTHER"})
                    assert wrong_batch.status_code == 422
                    bin_created = await client.post(f"/api/v1/zones/{zone.id}/bins", headers=admin, json={
                        "bin_code": code + "-BIN-001", "bin_name": "Fixture bin", "capacity": 10, "capacity_uom": "SET",
                    })
                    assert bin_created.status_code in {200, 201}, bin_created.text
                    bin_qr = bin_created.json()["qr_identifier"]
                    assert bin_qr.startswith("QR-") and bin_qr != child
                    putaway = {"task_id": str(task.id), "grn_qr_code": child, "bin_qr_code": bin_qr, "quantity": 1,
                               "confirmation_id": marker}
                    posted = await client.post(storage + "/execute-putaway", headers=admin, json=putaway)
                    assert posted.status_code == 200, posted.text
                    retry = await client.post(storage + "/execute-putaway", headers=admin, json=putaway)
                    assert retry.json()["duplicate_confirmation"]
                    assert (await client.post(storage + "/execute-putaway", headers=admin,
                                              json={**putaway, "confirmation_id": marker + "B"})).status_code == 409
                    destination = await client.post(f"/api/v1/zones/{zone.id}/bins", headers=admin, json={
                        "bin_code": code + "-BIN-002", "bin_name": "Fixture destination", "capacity": 10, "capacity_uom": "SET",
                    })
                    assert destination.status_code == 201, destination.text
                    inventory = "/api/storage/inventory"
                    detail_path = f"{inventory}/materials/{code}/detail"
                    assert (await client.get(detail_path, headers=gate)).status_code == 403
                    detail = await client.get(detail_path, headers=admin)
                    assert detail.status_code == 200 and any(row["qr_payload"] == child for row in detail.json()["batches"])
                    for value, kind in ((bin_qr, "LOCATION"), (child, "MATERIAL")):
                        resolved = await client.post(inventory + "/universal-scan", headers=admin, json={"scan_code": value})
                        assert resolved.status_code == 200 and resolved.json()["entity_type"] == kind
                    transferred = await client.post(inventory + "/bin-transfer", headers=admin, json={
                        "material_code": code, "source_bin_code": code + "-BIN-001", "destination_bin_code": code + "-BIN-002",
                        "quantity": 1, "reason": "Space Optimization", "mobile_controlled_mode": True,
                        "scanned_source_bin_qr": bin_qr, "scanned_dest_bin_qr": destination.json()["qr_identifier"],
                        "scanned_material_qr": child,
                    })
                    assert transferred.status_code == 200, transferred.text

                async with factory() as db:
                    assert await db.scalar(select(func.count()).select_from(InventoryReceiptPostingModel)
                                           .where(InventoryReceiptPostingModel.item_code == code)) == 1
                    assert await db.scalar(select(func.count()).select_from(GrnBatchQrModel)
                                           .where(GrnBatchQrModel.item_code == code)) == 1
                    assert await db.scalar(select(func.count()).select_from(GrnDamageQrModel)
                                           .where(GrnDamageQrModel.grn_line_id == damaged.id)) == 0
                    assert await db.scalar(select(func.count()).select_from(GrnDamageLotModel)
                                           .where(GrnDamageLotModel.grn_line_id == damaged.id)) == 1
                    assert await db.scalar(select(func.count()).select_from(identities)
                                           .where(identities.c.material_id == material.id)) == 2
                    movement = await db.scalar(select(PutawayMovementModel).where(PutawayMovementModel.putaway_task_id == task.id))
                    assert movement.material_package_qr_id == child_id and movement.material_scan == child
                    transfer = await db.scalar(select(InventoryMovementHistoryModel).where(
                        InventoryMovementHistoryModel.material_code == code, InventoryMovementHistoryModel.movement_type == "TRANSFER",
                    ))
                    assert transfer.material_qr == child and transfer.batch_lot == task.batch_number
                    assert await db.scalar(select(func.sum(MaterialStockModel.on_hand_quantity))
                                           .where(MaterialStockModel.material_code == code)) == 1
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
