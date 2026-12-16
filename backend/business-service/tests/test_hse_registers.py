import json
import os
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.business_time import ist_today
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.modules.hse.phase2 import router
from app.modules.hse.router import router as permits
from app.security.dependencies import CurrentUser, get_current_user


@pytest.mark.asyncio
async def test_registers_and_reports_round_trip():
    if os.getenv("WAREHUB_HSE_LOCAL_TEST") != "1":
        pytest.skip("Opt in to the rollback-only local PostgreSQL test")
    settings = get_settings()
    target = make_url(settings.database_url)
    assert (settings.environment, target.host, target.port or 5432, target.database) == ("local", "127.0.0.1", 5432, "ams_business")
    engine = create_async_engine(settings.database_url)
    app = FastAPI()
    app.include_router(router)
    app.include_router(permits)
    account_id = str(uuid4())

    async def auth(request: Request):
        role = request.headers.get("x-role", "SAFETY_ENGINEER")
        return CurrentUser(subject="hse-fixture", username="hse-fixture", roles=[role], permissions=[],
                           raw_claims={}, staff_account_id=account_id, session_id=account_id)

    day = ist_today()
    prefix = "/api/v1/hse"
    marker = uuid4().hex[:10]
    location = f"Fixture {marker}"
    monitor = {"x-role": "HEAD_ADMIN"}

    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            factory = async_sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")

            async def session():
                async with factory() as db:
                    uow = UnitOfWork()
                    uow.session = db
                    try:
                        yield uow
                        await db.commit()
                    except Exception:
                        await db.rollback()
                        raise

            app.dependency_overrides[get_current_user] = auth
            app.dependency_overrides[get_uow] = session
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hse-fixture") as client:
                    async def create(module, data, *, related=None, purpose="", file=None, status="", headers=None):
                        body = dict(title=f"{module} {marker}", location=location, event_date=day.isoformat(),
                                    status=status, related_id=related, data=data)
                        return await client.post(prefix + "/registers/" + module, headers=headers,
                            data={"payload": json.dumps(body), "purpose": purpose},
                            files={"files": file} if file else None)

                    async def record(module, data, **kwargs):
                        response = await create(module, data, **kwargs)
                        assert response.status_code == 201, response.text
                        return response.json()

                    async def move(row, state, remarks=""):
                        response = await client.post(prefix + f"/records/{row['id']}/transition",
                                                     json={"status": state, "remarks": remarks})
                        assert response.status_code == 200, response.text
                        return response.json()

                    async def file_get(row, headers=None):
                        return await client.get(prefix + f"/records/{row['id']}/files/{row['attachments'][0]['id']}", headers=headers)

                    equipment = await record("equipment", {"category":"Lifting", "responsible":"Safety"})
                    lookup = await client.get(prefix + "/equipment-qr", params={"payload": equipment["qr"]})
                    assert lookup.json()["id"] == equipment["id"]
                    assert (await client.get(prefix + "/equipment-qr", params={"payload":"DG-001-SM-001"})).status_code == 404
                    pdf = ("fixture.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")
                    inspection = await record("inspections", {"agency":"Inspection Agency", "inspector":"Fixture Inspector",
                        "certificate_number":"CERT-1", "result":"Passed", "expiry_date":(day + timedelta(days=7)).isoformat()},
                        related=equipment["id"], purpose="certificate", file=pdf)
                    assert inspection["status"] == "Expiring Soon"
                    assert (await file_get(inspection, monitor)).content == pdf[1]
                    assert (await client.get(prefix + f"/records/{equipment['id']}")).json()["history"][0]["id"] == inspection["id"]
                    alerts = await client.get(prefix + "/registers/inspections", params={"location": location}, headers=monitor)
                    assert [item["id"] for item in alerts.json()["attention"]] == [inspection["id"]]

                    observation = await record("observations", {"type":"Unsafe Act","time":"13:30","severity":"High","description":"Fixture",
                        "reported_by":"Reporter","responsible":"Safety","corrective_action":"Fixture action"}, purpose="closure", file=pdf)
                    for state in ("Assigned","In Progress","Verification","Closed"):
                        observation = await move(observation, state, "Verified closure")
                    assert (await move(observation, "Open", "Recheck"))["status"] == "Open"
                    incident = await record("incidents", {"classification":"Incident","time":"13:30","severity":"High",
                        "description":"Sensitive description","persons":"Sensitive person","injury":"Sensitive injury"}, purpose="documents", file=pdf)
                    restricted = (await client.get(prefix + f"/records/{incident['id']}", headers=monitor)).json()
                    assert restricted["sensitive_restricted"] and "injury" not in restricted["data"] and restricted["attachments"] == []
                    assert (await file_get(incident, monitor)).status_code == 403
                    await record("near-misses", {"time":"13:30","severity":"Low","description":"Fixture","consequences":"Potential damage"})
                    await record("training", {"category":"Induction","trainer":"Trainer","duration":30,"employees":2,"contractors":1,
                        "participants":"Employee A\nEmployee B\nContractor A"}, status="Completed")
                    await record("toolbox", {"time":"13:30","trainer":"Trainer","department":"Safety","attendees":4,"duration":15,"points":"Fixture"})
                    hours_data = {"employees":2, "contractors":1, "regular_hours":"24.25", "overtime_hours":"1.50"}
                    hours = await record("hours", hours_data)
                    assert hours["data"]["total_hours"] == "25.75"
                    assert (await create("hours", hours_data)).status_code == 409

                    sop_data = {"category":"Training fixture", "description":"Fixture", "version":"1", "review_date":day.isoformat(),"owner":"Safety"}
                    sop = await record("sops", sop_data, purpose="sop", file=pdf)
                    sop = await move(sop, "Published")
                    revision = await record("sops", {**sop_data,"version":"2"}, related=sop["id"], purpose="sop", file=pdf)
                    revision = await move(revision, "Published")
                    assert {item["version"]:item["status"] for item in revision["history"]} == {"1":"Superseded","2":"Published"}
                    assert (await file_get(sop)).content == pdf[1]

                    response = await client.get(prefix + "/reports", params={"location":location}, headers=monitor)
                    assert response.status_code == 200, response.text
                    metrics = response.json()["metrics"]
                    assert metrics["person-hours"] == 25.75 and metrics["employee-attendance"] == 2
                    assert metrics["incidents"] == metrics["near-misses"] == 1
                    assert metrics["inspections:Expiring Soon"] == 1
                    assert any(month.get("observation-closures") == 1 for month in response.json()["trend"])
                    export = await client.get(prefix + "/reports", params={"location":location,"module":"hours","export":"true"})
                    assert export.status_code == 200 and hours["number"] in export.text and "25.75" in export.text
                    assert (await create("hours", hours_data, headers=monitor)).status_code == 403
                    assert (await client.get(prefix + "/reports", headers={"x-role":"WAREHOUSE_MANAGER"})).status_code == 403
                    assert len((await client.get(prefix + "/templates")).json()) == 6
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
