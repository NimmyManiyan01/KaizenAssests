import io
import json
from uuid import uuid4

import cv2
import httpx
import pytest
import pytest_asyncio
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Request
from PIL import Image
from sqlalchemy import event, func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.material_package_api import get_current_user, router
from app.common.persistence.material_packages import bom, catalogue, identities, metadata, packages, templates
from app.common.persistence.models import AsnLineModel, AsnModel, MaterialModel, MaterialStockModel, SupplierModel, supplier_material_link
from app.database.session import UnitOfWork, get_uow
from app.modules.gate.infrastructure.persistence import models as gate_models  # noqa: F401
from app.modules.receiving.infrastructure.persistence.models import GrnLineModel, GrnModel
from app.modules.storage.infrastructure.persistence.models import InventoryLocationBalanceModel, PutawayTaskModel, StorageLocationModel
from app.security.dependencies import CurrentUser
from app.security.supplier_scope import permits_managed_supplier_request
from app.security.system_admin_scope import permits_head_admin_request

URL = "/api/v1/material-packages"
ORG, OTHER = uuid4(), uuid4()
COMPONENT_NAMES = [
    "Radiator", "AVM Pads with Base frame", "MV/LV Panels", "GCP Panel",
    "Fuel Tanks, Fuel Pipelines, Valves, Instruments & Accessories.",
    "Exhaust Silencer, Exhaust Pipes & Bellows.", "Fuel Coolers with Flexible Hoses",
    "Busducts with end flange & Flexibles", "Cable trays", "Power Cables with Adaptor box",
    "Cold shrink termination kits for HT Cables", "Control Cables with End termination",
]


def png(payload):
    pixels = cv2.QRCodeEncoder_create().encode(payload)
    pixels = cv2.copyMakeBorder(pixels, 5, 5, 5, 5, cv2.BORDER_CONSTANT, value=255)
    return Image.fromarray(pixels).resize((pixels.shape[1] * 7, pixels.shape[0] * 7), Image.Resampling.NEAREST)


def bytes_for(image, encoding="PNG"):
    output = io.BytesIO()
    image.save(output, format=encoding)
    return output.getvalue()


def supplier(user, code):
    return SupplierModel(
        id=user, supplier_name=code, registered_company_name=code, supplier_code=code,
        status="Active", vendor_type="SUPPLIER", industry="GENERAL", gstin=code,
    )


from sqlalchemy.pool import StaticPool

@pytest_asyncio.fixture
async def setup():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    tables = {
        SupplierModel.__table__, MaterialModel.__table__, MaterialStockModel.__table__,
        supplier_material_link, templates, catalogue, bom, packages, identities,
        *(metadata.tables[name] for name in (
            "asn", "asn_line", "grn", "grn_line", "putaway_task", "inventory_location_balance",
            "inventory_movement_history",
        )),
    }
    pending = list(tables)
    while pending:
        table = pending.pop()
        dependencies = {fk.column.table for fk in table.foreign_keys} - tables
        tables.update(dependencies)
        pending.extend(dependencies)
    async with engine.begin() as connection:
        await connection.run_sync(lambda db: metadata.create_all(db, tables=list(tables)))
    async with factory() as db:
        db.add_all([supplier(ORG, "QR-FIXTURE"), supplier(OTHER, "QR-OTHER"),
                    MaterialModel(material_code="QR-LEGACY", material_name="Earlier legacy material", category="Demo")])
        await db.flush()
        await db.execute(templates.insert(), [
            dict(code="DG", name="DG Set", planned=138, provisional=True),
            dict(code="AE", name="Acoustic Enclosure", planned=138, provisional=True),
        ])
        await db.execute(catalogue.insert(), [dict(id=index, name=name) for index, name in enumerate(COMPONENT_NAMES, 1)])
        await db.execute(bom.insert(), [
            dict(template_code=code, component_id=index, quantity=1, uom="PCS", tracking="INDIVIDUAL")
            for code in ("DG", "AE") for index in range(1, len(COMPONENT_NAMES) + 1)
        ])
        await db.commit()

    async def db_session():
        async with factory() as db:
            uow = UnitOfWork()
            uow.session = db
            yield uow

    def account(request: Request):
        identity = request.headers.get("authorization")
        if identity == "head":
            if not permits_head_admin_request(request.url.path, request.method):
                raise HTTPException(403)
            return CurrentUser(subject=identity, username=identity, roles=["HEAD_ADMIN"], permissions=[],
                               raw_claims={}, staff_account_id=str(uuid4()), session_id=str(uuid4()))
        if identity not in {"writer", "reader", "other"}:
            raise HTTPException(401)
        access = "READ" if identity == "reader" else "WRITE"
        if not permits_managed_supplier_request(request.url.path, request.method, role="SUPPLIER_USER",
                                                permissions={"/supplier-materials": access}):
            raise HTTPException(403)
        return CurrentUser(subject=identity, username=identity, roles=["SUPPLIER"],
                           permissions=["material:read"] + (["material:write"] if access == "WRITE" else []),
                           raw_claims={"supplier_id": str(OTHER if identity == "other" else ORG)})

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = account
    app.dependency_overrides[get_uow] = db_session
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, factory
    finally:
        await engine.dispose()


async def register(client, payload, *, kind="DG", additional_components=None, auth="writer", image=None, jpeg=False):
    encoding = "JPEG" if jpeg else "PNG"
    return await client.post(
        URL, headers={"authorization": auth},
        data={"registration": json.dumps({"type": kind, "additional_components": additional_components or []})},
        files={"image": ("fixture.jpg" if jpeg else "fixture.png", image or bytes_for(png(payload), encoding),
                         "image/jpeg" if jpeg else "image/png")},
    )


@pytest.mark.asyncio
async def test_registration_lookup_scope_and_inventory(setup):
    client, factory = setup
    headers = {"authorization": "writer"}
    fixture_qr = "  fixture://DG ORIGINAL  "
    dg_image = bytes_for(png(fixture_qr))
    dg = await register(client, fixture_qr, image=dg_image, additional_components=[
        dict(name="Fixture additional component", quantity="4.25", uom="METER", tracking="BATCH"),
    ])
    assert dg.status_code == 201, dg.text
    ae = await register(client, "FIXTURE-AE", kind="AE", jpeg=True)
    assert ae.status_code == 201, ae.text
    dg, ae = dg.json(), ae.json()
    assert (dg["code"], ae["code"]) == ("DG-001", "AE-001")
    assert dg["parent_qr"] == fixture_qr
    assert len(dg["children"]) == 13
    assert len(ae["children"]) == 12
    assert {child["payload"] for child in dg["children"]}.isdisjoint(child["payload"] for child in ae["children"])
    assert ae["children"][0]["name"] == "Radiator"
    assert float(dg["children"][12]["quantity"]) == 4.25
    assert (await register(client, fixture_qr)).status_code == 409
    assert (await register(client, dg["children"][0]["payload"])).status_code == 409

    for actor in ("reader", "head"):
        parent = await client.post(URL + "/lookup", headers={"authorization": actor}, json={"payload": fixture_qr})
        assert parent.json()["package"] == dg and parent.json()["matched_child"] is None
        child = await client.post(URL + "/lookup", headers={"authorization": actor}, json={"payload": dg["children"][12]["payload"]})
        assert child.json()["package"] == dg and child.json()["matched_child"] == dg["children"][12]
        assert (await register(client, "DISALLOWED-FIXTURE", auth=actor)).status_code == 403
    package_url = f"{URL}/{dg['id']}"
    assert (await client.get(package_url + "/image")).status_code == 401
    assert (await client.get(package_url + "/image", headers={"authorization": "other"})).status_code == 404
    assert (await client.get(package_url + "/image", headers=headers)).content == dg_image
    assert (await client.patch(package_url, headers={"authorization": "reader"}, json={"description": "no"})).status_code == 403
    assert (await client.patch(package_url, headers=headers, json={"parent_qr": "no"})).status_code == 422
    edited = await client.patch(package_url, headers=headers, json={
        "material_name": "DG Set - fixture correction", "description": "Fixture notes",
    })
    assert edited.json()["name"] == "DG Set - fixture correction"
    assert edited.json()["code"] == "DG-001" and edited.json()["parent_qr"] == fixture_qr
    assert edited.json()["children"] == dg["children"]
    assert (await client.patch(package_url, headers=headers, json={"material_name": "   "})).status_code == 422
    filtered = await client.get(URL, headers=headers, params={"search": dg["children"][0]["payload"], "type": "DG"})
    assert filtered.json()["total"] == 1 and filtered.json()["child_count"] == 25
    configs = (await client.get(URL + "/templates", headers=headers)).json()
    assert {template["code"] for template in configs} == {"DG", "AE"}
    assert all(template["provisional"] and len(template["components"]) == 12 for template in configs)
    assert all(component["quantity"] == 1 and component["uom"] == "PCS" and component["tracking"] == "INDIVIDUAL"
               for template in configs for component in template["components"])
    custom_payload = json.dumps({"type": "DG", "components": [{"component_id": 1, "quantity": 1, "uom": "PCS", "tracking": "BATCH"}]})
    rejected_client_components = await client.post(URL, headers=headers, data={"registration": custom_payload},
        files={"image": ("fixture.png", bytes_for(png("CLIENT-CANNOT-SET-BOM")), "image/png")})
    assert rejected_client_components.status_code == 422
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(MaterialStockModel)) == 0
        assert await db.scalar(select(MaterialModel.id).where(MaterialModel.material_code == "QR-LEGACY"))
        snapshot = await db.scalar(select(MaterialModel.sub_materials).where(MaterialModel.material_code == dg["code"]))
        assert snapshot[0] == {"name": "Radiator", "quantity": 1.0, "uom": "PCS", "code": "DG-001-COMP-001"}
        assert not {row["code"] for row in snapshot}.intersection(child["payload"] for child in dg["children"])
    changed_identity = await client.patch(package_url, headers=headers, json={
        "material_code": "AE-007", "type": "AE", "status": "Inactive",
    })
    assert changed_identity.status_code == 200, changed_identity.text
    assert (changed_identity.json()["code"], changed_identity.json()["type"], changed_identity.json()["status"]) == (
        "AE-007", "AE", "Inactive",
    )
    assert changed_identity.json()["parent_qr"] == fixture_qr and changed_identity.json()["children"] == dg["children"]
    assert (await client.patch(package_url, headers=headers, json={"material_code": "AE-001"})).status_code == 409
    assert (await client.patch(package_url, headers=headers, json={"material_code": "DG-009"})).status_code == 422


@pytest.mark.asyncio
async def test_supplier_search_tracks_exact_child_and_confirmed_location(setup):
    client, factory = setup
    registered = await register(client, "FIXTURE-TRACKING")
    assert registered.status_code == 201, registered.text
    package = registered.json()
    assert package["position"]["stage"] == "Registered · awaiting shipment"
    stored, damaged, *_ = package["children"]
    now = datetime.now(timezone.utc)
    async with factory() as db:
        asn = AsnModel(asn_number="ASN-TRACKING", supplier_id=ORG, status="DISPATCHED")
        db.add(asn)
        await db.flush()
        db.add(AsnLineModel(asn_id=asn.id, material_id=package["id"], item_code=package["code"], shipped_quantity=1))
        await db.commit()
        asn_id = asn.id

    headers = {"authorization": "reader"}
    in_transit = await client.get(URL, headers=headers, params={"search": package["code"]})
    assert in_transit.json()["items"][0]["position"] == {
        "stage": "In transit", "locations": [], "reference": "ASN-TRACKING",
    }

    async with factory() as db:
        # A repeated receipt uses its ASN line without a direct package FK.
        receipt = GrnModel(grn_number="GRN-TRACKING", asn_id=asn_id, status="COMPLETED")
        location = StorageLocationModel(location_code="LOC-TRACKING", warehouse_id="WH-TEST",
                                        zone="Zone 1", rack="Rack 1", bin="Bin 1", capacity=5)
        db.add_all([receipt, location])
        await db.flush()
        db.add(GrnLineModel(grn_id=receipt.id, item_code=package["code"], uom="SET", ordered_quantity=1,
                            received_quantity=1, balance_quantity=0,
                            rejected_sub_materials=[{"qr_payload": damaged["payload"]}]))
        stock_task = PutawayTaskModel(
            task_number="PT-STORED", grn_id=receipt.id, grn_number=receipt.grn_number, warehouse_id="WH-TEST",
            item_code=stored["payload"], material_name=stored["name"], quantity=0, uom="PCS",
            batch_number="GRN-TRACKING+0001", status="COMPLETED", created_by="fixture", created_at=now,
        )
        hold_task = PutawayTaskModel(
            task_number="PT-DAMAGED", grn_id=receipt.id, grn_number=receipt.grn_number, warehouse_id="WH-TEST",
            item_code=damaged["payload"], material_name=damaged["name"], quantity=1, uom="PCS",
            status="QC_HOLD", created_by="fixture", created_at=now, destination_location_id=location.id,
        )
        db.add_all([stock_task, hold_task])
        await db.flush()
        db.add(InventoryLocationBalanceModel(
            material_code=stored["payload"], material_name=stored["name"], batch_number=stock_task.batch_number,
            storage_location_id=location.id, warehouse_id="WH-TEST", quantity=1, available_quantity=1, uom="PCS",
            last_putaway_task_id=stock_task.id, last_grn_number=receipt.grn_number, updated_at=now,
        ))
        await db.commit()

    for query in (stored["payload"], stored["name"]):
        result = await client.get(URL, headers=headers, params={"search": query})
        assert result.json()["items"][0]["position"] == {
            "stage": "In warehouse", "locations": ["WH-TEST / Zone 1 / Rack 1 / Bin 1"], "reference": "GRN-TRACKING",
        }
    held = await client.get(URL, headers=headers, params={"search": damaged["payload"]})
    assert held.json()["items"][0]["position"]["stage"] == "Damage hold · awaiting storage"
    assert held.json()["items"][0]["position"]["locations"] == []
    detail = await client.get(f"{URL}/{package['id']}", headers=headers)
    assert detail.json()["position"]["stage"] == "Mixed stages"
    assert detail.json()["children"][0]["position"]["stage"] == "In warehouse"
    outsider = {"authorization": "other"}
    assert (await client.get(URL, headers=outsider, params={"search": stored["payload"]})).json()["items"] == []
    assert (await client.get(f"{URL}/{package['id']}", headers=outsider)).status_code == 404


@pytest.mark.asyncio
async def test_dg_and_ae_codes_follow_independent_first_available_sequences(setup):
    client, factory = setup
    async with factory() as db:
        await db.execute(templates.update().where(templates.c.code == "DG").values(next_number=7))
        await db.execute(templates.update().where(templates.c.code == "AE").values(next_number=4))
        await db.commit()

    previews = {row["code"]: row["next_code"] for row in (await client.get(
        URL + "/templates", headers={"authorization": "writer"},
    )).json()}
    assert previews == {"DG": "DG-001", "AE": "AE-001"}

    dg_first = await register(client, "SEQUENCE-DG-001")
    ae_first = await register(client, "SEQUENCE-AE-001", kind="AE")
    dg_second = await register(client, "SEQUENCE-DG-002")
    assert [dg_first.json()["code"], dg_second.json()["code"], ae_first.json()["code"]] == [
        "DG-001", "DG-002", "AE-001",
    ]
    previews = {row["code"]: row["next_code"] for row in (await client.get(
        URL + "/templates", headers={"authorization": "writer"},
    )).json()}
    assert previews == {"DG": "DG-003", "AE": "AE-002"}


@pytest.mark.asyncio
async def test_bad_upload_and_transaction_rollback(setup):
    client, factory = setup
    assert (await register(client, "", image=b"not an image")).status_code == 422
    assert (await register(client, "", image=bytes_for(Image.new("RGB", (240, 240), "white")))).status_code == 422
    left, right = png("FIXTURE-LEFT"), png("FIXTURE-RIGHT")
    combined = Image.new("L", (left.width + right.width + 60, max(left.height, right.height)), 255)
    combined.paste(left, (0, 0))
    combined.paste(right, (left.width + 60, 0))
    assert (await register(client, "", image=bytes_for(combined))).status_code == 422

    async with factory() as db:
        await db.execute(text("CREATE TRIGGER reject_fixture_child BEFORE INSERT ON material_package_qr "
                              "WHEN NEW.kind = 'CHILD' BEGIN SELECT RAISE(ABORT, 'test rollback'); END"))
        await db.commit()
    assert (await register(client, "FIXTURE-ROLLBACK")).status_code == 409
    async with factory() as db:
        for table in (packages, identities, supplier_material_link):
            assert await db.scalar(select(func.count()).select_from(table)) == 0
        assert await db.scalar(select(templates.c.next_number).where(templates.c.code == "DG")) == 1
        assert await db.scalar(select(func.count()).select_from(MaterialModel)) == 1


@pytest.mark.asyncio
async def test_parent_child_namespace_collision(setup):
    client, _ = setup
    first = await register(client, "DG-001-SM-001")
    assert first.status_code == 201, first.text
    assert first.json()["children"][0]["payload"].startswith("DG-001-SM-001-")
    assert first.json()["parent_qr"] == "DG-001-SM-001"
