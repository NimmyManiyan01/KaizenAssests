import json
import os
import asyncio
from io import BytesIO
from zipfile import ZipFile
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Request
from sqlalchemy.engine import make_url
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.business_time import ist_today
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.database import session as database_session
from app.modules.hse.phase2 import next_tracking_id, router, visible_status
from app.modules.hse.exports import excel_report
from app.modules.hse.router import router as permits
from app.modules.hse import reminders
from app.common.persistence.models import NotificationModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel, UserSessionModel
from app.security.dependencies import CurrentUser, get_current_user


@pytest.mark.asyncio
async def test_registers_and_reports_round_trip(monkeypatch):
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
    assignee_id = uuid4()

    async def auth(request: Request):
        role = request.headers.get("x-role", "SAFETY_ENGINEER")
        principal = str(assignee_id) if request.headers.get("x-assigned") else account_id
        permissions = [value for value in request.headers.get("x-permissions", "").split(",") if value]
        username = request.headers.get("x-username", "hse-fixture")
        return CurrentUser(subject=username, username=username, roles=[role], permissions=permissions,
                           raw_claims={}, staff_account_id=principal, session_id=principal)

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
                async with factory.begin() as db:
                    db.add(UserAccountModel(id=assignee_id, username=marker, employee_id=marker,
                                            full_name="Rollback-only fixture", email=f"{marker}@example.invalid",
                                            role="WAREHOUSE_OPERATOR", password_hash="unusable-test-fixture"))
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hse-fixture") as client:
                    async def create(module, data, *, related=None, purpose="", file=None, status="", headers=None, attendance=None):
                        body = dict(title=f"{module} {marker}", location=location, event_date=day.isoformat(),
                                    status=status, related_id=related, data=data, attendance=attendance)
                        return await client.post(prefix + "/registers/" + module, headers=headers,
                            data={"payload": json.dumps(body), "purpose": purpose},
                            files={"files": file} if file else None)

                    async def record(module, data, **kwargs):
                        response = await create(module, data, **kwargs)
                        assert response.status_code == 201, response.text
                        return response.json()

                    async def move(row, state, remarks="", headers=None):
                        response = await client.post(prefix + f"/records/{row['id']}/transition",
                                                     json={"status": state, "remarks": remarks}, headers=headers)
                        assert response.status_code == 200, response.text
                        return response.json()

                    async def file_get(row, headers=None):
                        return await client.get(prefix + f"/records/{row['id']}/files/{row['attachments'][0]['id']}", headers=headers)

                    equipment = await record("equipment", {"category":"Lifting Equipment", "responsible":"Safety"})
                    second = await record("equipment", {"category":"Lifting Equipment", "responsible":"Safety"})
                    assert equipment["number"] != second["number"]
                    edit = await client.patch(prefix + f"/records/{equipment['id']}", data={"payload": json.dumps(dict(
                        title=equipment["title"], location=location, event_date=day.isoformat(), status="Inactive",
                        data={"category": "Lifting Equipment", "responsible": "Safety"}))})
                    assert edit.status_code == 200 and edit.json()["status"] == "Inactive"
                    equipment = await move(equipment, "Active")
                    equipment = await move(equipment, "Inactive")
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
                    monkeypatch.setattr(reminders, "session_scope", factory.begin)
                    scheduler = AsyncIOScheduler()
                    reminders.schedule_inspection_reminders(scheduler)
                    job = scheduler.get_job("hse-inspection-expiry")
                    assert job.trigger.interval == timedelta(hours=1)
                    assert job.func is reminders.remind_inspection_expiry
                    completed = asyncio.get_running_loop().create_future()
                    scheduler.add_listener(completed.set_result, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)
                    scheduler.start(paused=True)
                    try:
                        job.modify(next_run_time=datetime.now(timezone.utc))
                        scheduler.resume()
                        outcome = await asyncio.wait_for(completed, timeout=10)
                        assert outcome.exception is None
                    finally:
                        scheduler.shutdown()
                    await job.func()
                    async with factory.begin() as db:
                        count = await db.scalar(select(func.count()).select_from(NotificationModel).where(
                            NotificationModel.notification_type == reminders.REMINDER_TYPE,
                            NotificationModel.idempotency_key.contains(inspection["id"]),
                        ))
                        assert count == 2

                    observation = await record("observations", {"type":"Unsafe Act","time":"13:30","severity":"High","description":"Fixture",
                        "reported_by":"Reporter","assignee_username":marker, "target_date":(day - timedelta(days=1)).isoformat()})
                    async with factory.begin() as db:
                        await reminders.generate_overdue_action_reminders(db, today=day)
                        await reminders.generate_overdue_action_reminders(db, today=day)
                        overdue_notices = await db.scalars(select(NotificationModel).where(
                            NotificationModel.notification_type == reminders.OVERDUE_ACTION_TYPE,
                            NotificationModel.idempotency_key.like(f"hse-overdue:{observation['number']}:%"),
                        ))
                        assert len(overdue_notices.all()) == 2
                    overdue = await client.get(prefix + "/registers/observations", params={"location": location, "severity": "High"})
                    assert overdue.json()["kpis"]["Overdue"] == 1
                    observation = await move(observation, "Assigned")
                    worker = {"x-role": "WAREHOUSE_OPERATOR", "x-assigned": "yes"}
                    stranger = {"x-role": "WAREHOUSE_OPERATOR"}
                    query = prefix + "/assigned-actions"
                    assert [item["id"] for item in (await client.get(query, headers=worker)).json()] == [observation["id"]]
                    assert (await client.get(query, headers=stranger)).json() == []
                    endpoint = f"{query}/{observation['id']}/evidence"
                    assert (await client.post(endpoint, headers=stranger, data={"correction": "Unassigned"},
                                              files={"files": pdf})).status_code == 404
                    sent = await client.post(endpoint, headers=worker, data={"correction": "Fixture action"}, files={"files": pdf})
                    assert sent.status_code == 200 and sent.json()["status"] == "Pending Verification"
                    observation = (await client.get(prefix + f"/records/{observation['id']}")).json()
                    assert (await file_get(observation, worker)).status_code == 403
                    observation = await move(observation, "Closed", "Verified closure")
                    assert observation["verified"]["remarks"] == "Verified closure" and observation["completed_on"]
                    assert len(observation["workflow_history"]) == 5
                    assert (await move(observation, "Open", "Recheck"))["status"] == "Open"
                    incident = await record("incidents", {"classification":"Incident","time":"13:30","severity":"High",
                        "description":"Sensitive description","persons":"Sensitive person","injury":"Sensitive injury",
                        "responsible": "Safety", "corrective_action": "Repaired"}, purpose="closure", file=pdf)
                    restricted = (await client.get(prefix + f"/records/{incident['id']}", headers=monitor)).json()
                    assert restricted["sensitive_restricted"] and "injury" not in restricted["data"] and restricted["attachments"] == []
                    assert (await file_get(incident, monitor)).status_code == 403
                    assert restricted.get("workflow_history") is None
                    for state in ("Under Investigation", "Corrective Action", "Pending Verification", "Closed"):
                        incident = await move(incident, state, "Verified")
                    near = await record("near-misses", {"time":"13:30","severity":"Low","description":"Fixture",
                        "consequences":"Potential damage", "responsible":"Safety", "corrective_action":"Secured"},
                        purpose="closure", file=pdf)
                    for state in ("Assigned", "In Progress", "Pending Verification", "Closed"):
                        near = await move(near, state, "Verified")
                    assert near["verified"]["remarks"] == "Verified"
                    await record("training", {"category":"Induction","trainer":"Trainer","duration":30,"employees":2,"contractors":1,
                        "participants":"Employee A\nEmployee B\nContractor A"}, status="Completed")
                    roster = [dict(employee_id=str(assignee_id), status="Present"),
                              dict(reference=f"worker-{marker}", name="External worker", status="Present")]
                    session = await record("training", {"category":"Induction","trainer":"Trainer","duration":60},
                                           status="Completed", attendance=roster)
                    session_detail = (await client.get(prefix + f"/records/{session['id']}")).json()
                    assert len(session_detail["attendance"]) == 2 and session_detail["status"] == "Completed"
                    duplicate = await create("training", {"category":"Induction","trainer":"Trainer","duration":60},
                                             status="Completed", attendance=[roster[1], roster[1]])
                    assert duplicate.status_code == 422
                    await record("toolbox", {"time":"13:30","trainer":"Trainer","department":"Safety","attendees":4,"duration":15,"points":"Fixture"})
                    hours_data = {"employees":2, "contractors":1, "regular_hours":"24.25", "overtime_hours":"1.50"}
                    hours = await record("hours", hours_data)
                    assert hours["data"]["total_hours"] == "25.75"
                    assert (await create("hours", hours_data)).status_code == 409

                    sop_data = {"category":"Training fixture", "description":"Fixture", "version":"1", "review_date":day.isoformat(),"owner":"Safety"}
                    sop = await record("sops", sop_data, purpose="sop", file=pdf)
                    sop = await move(sop, "Under Review")
                    reviewer = {"x-username": "independent-sop-reviewer", "x-permissions": "hse:sop:review"}
                    publisher = {"x-username": "independent-sop-publisher", "x-permissions": "hse:sop:publish"}
                    sop = await move(sop, "Approved", "Fixture review approved", reviewer)
                    sop = await move(sop, "Published", headers=publisher)
                    revision = await record("sops", {**sop_data,"version":"2"}, related=sop["id"], purpose="sop", file=pdf)
                    revision = await move(revision, "Under Review")
                    revision = await move(revision, "Approved", "Fixture revision approved", reviewer)
                    revision = await move(revision, "Published", headers=publisher)
                    assert {item["version"]:item["status"] for item in revision["history"]} == {"1":"Superseded","2":"Published"}
                    assert (await client.post(prefix + f"/records/{revision['id']}/transition",
                        json={"status":"Archived"})).status_code == 403
                    assert (await file_get(sop)).content == pdf[1]

                    response = await client.get(prefix + "/reports", params={"location":location}, headers=monitor)
                    assert response.status_code == 200, response.text
                    metrics = response.json()["metrics"]
                    assert metrics["person-hours"] == 25.75 and metrics["employee-attendance"] == 3
                    assert metrics["incidents"] == metrics["near-misses"] == 1
                    assert metrics["inspections:Expiring Soon"] == 1
                    assert any(inspection["number"] in item["message"] for item in response.json()["inspection_reminders"])
                    assert any(observation["number"] in item["message"]
                               for item in response.json()["overdue_action_reminders"])
                    assert any(month.get("observation-closures") == 1 for month in response.json()["trend"])
                    export = await client.get(prefix + "/reports", params={"location":location,"module":"hours","export":"true"})
                    assert export.status_code == 200 and hours["number"] in export.text and "25.75" in export.text
                    xlsx = await client.get(prefix + "/reports", params={"location":location,"module":"hours",
                        "export":"true", "format":"xlsx"})
                    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
                    assert (await create("hours", hours_data, headers=monitor)).status_code == 403
                    assert (await client.get(prefix + "/reports", headers={"x-role":"WAREHOUSE_MANAGER"})).status_code == 403
                    catalog = (await client.get(prefix + "/templates")).json()
                    # The checklist lock is off for now, so no checklist reports itself as demonstration only.
                    assert len(catalog) == 6 and not any(template["demo_only"] for template in catalog)
                    renewed = await record("inspections", {"agency": "Inspection Agency", "inspector": "Fixture Inspector",
                        "certificate_number": "CERT-2", "result": "Passed", "valid_from": day.isoformat(),
                        "expiry_date": (day + timedelta(days=60)).isoformat()},
                        related=equipment["id"], purpose="certificate", file=pdf)
                    history = (await client.get(prefix + f"/records/{equipment['id']}")).json()
                    assert history["status"] == "Inactive"
                    assert {item["id"] for item in history["history"]} == {inspection["id"], renewed["id"]}
                    assert [item["id"] for item in history["certifications"]] == [renewed["id"]]
                    assert renewed["status"] == "Valid" and (await file_get(inspection)).content == pdf[1]
                    permit = await client.post(prefix + "/permits", data={"permit": json.dumps(dict(
                        permit_type="COLD_WORK", description="Fixture", location=location,
                        responsible_person="Fixture", worker_count=1, starts_at=f"{day + timedelta(days=1)}T09:00:00+05:30",
                        ends_at=f"{day + timedelta(days=1)}T10:00:00+05:30", associated_equipment=equipment["number"],
                    ))})
                    assert permit.status_code == 201, permit.text
                    permit_detail = (await client.get(prefix + f"/permits/{permit.json()['id']}")).json()
                    assert permit_detail["demo_only"] is False
                    assert permit_detail["equipment_certifications"][0]["inspections"][0]["certificate_number"] == "CERT-2"
                    failed = await record("inspections", {"agency": "Inspection Agency", "inspector": "Fixture Inspector",
                        "result": "Failed"}, related=equipment["id"])
                    history = (await client.get(prefix + f"/records/{equipment['id']}")).json()
                    assert history["certifications"][0]["id"] == failed["id"]
                    assert history["certifications"][0]["status"] == "Failed"

                    # Exercise the production bearer/session resolver with rollback-only accounts.
                    expires = datetime.now(timezone.utc) + timedelta(minutes=5)
                    headers_by_role = {}
                    async with factory.begin() as db:
                        for role, token_prefix in (("SAFETY_ENGINEER", "safety-engineer-db-"),
                                                   ("HEAD_ADMIN", "head-admin-db-"),
                                                   ("WAREHOUSE_OPERATOR", "staff-db-token-")):
                            actor_id = assignee_id if role == "WAREHOUSE_OPERATOR" else uuid4()
                            if actor_id != assignee_id:
                                username = f"{marker}-{role.lower()}"
                                db.add(UserAccountModel(id=actor_id, username=username, employee_id=username,
                                                        full_name="Rollback-only fixture", email=f"{username}@example.invalid",
                                                        role=role, password_hash="unusable-test-fixture"))
                            secret = uuid4().hex
                            token = token_prefix + secret
                            body = secret if role == "WAREHOUSE_OPERATOR" else token
                            db.add(UserSessionModel(user_id=actor_id, token_hash=sha256(body.encode()).hexdigest(),
                                                    expires_at=expires))
                            headers_by_role[role] = {"Authorization": f"Bearer {token}"}
                    monkeypatch.setattr(database_session, "AsyncSessionFactory", factory)
                    app.dependency_overrides.pop(get_current_user)
                    for module in ("observations", "equipment", "inspections", "incidents", "near-misses"):
                        for role in ("SAFETY_ENGINEER", "HEAD_ADMIN"):
                            read = await client.get(prefix + "/registers/" + module, headers=headers_by_role[role],
                                                    params={"location": location})
                            assert read.status_code == 200 and read.json()["items"], read.text
                    assert (await client.get(query, headers=headers_by_role["WAREHOUSE_OPERATOR"])).status_code == 200
                    assert (await client.get(prefix + "/registers", headers=headers_by_role["WAREHOUSE_OPERATOR"])).status_code == 403
                    assert (await client.get(prefix + "/registers")).status_code == 401
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def test_excel_export_is_a_valid_namespaced_workbook():
    workbook = excel_report(["Record", "Value"], [["HRS-1", "25.75"]])
    with ZipFile(BytesIO(workbook)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml")
        assert b"<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"" in sheet
        assert b"HRS-1" in sheet and b"25.75" in sheet


@pytest.mark.parametrize(("module", "legacy", "current"), [
    ("training", "Scheduled", "Planned"), ("toolbox", "Recorded", "Completed"),
])
def test_legacy_session_statuses_keep_current_reporting_labels(module, legacy, current):
    row = SimpleNamespace(module=module, status=legacy)
    assert visible_status(row, date.today()) == current


@pytest.mark.parametrize(("result", "start", "expiry", "status"), [
    ("Failed", "2026-12-01", "2027-03-01", "Failed"),
    ("Pending", "2026-12-01", "2027-03-01", "Inspection Pending"),
    ("Passed", "2026-12-20", "2027-03-01", "Inspection Pending"),
    ("Passed", "2026-12-01", "2026-12-16", "Expired"),
    ("Passed", "2026-12-01", "2026-12-17", "Expiring Soon"),
    ("Passed", "2026-12-01", "2027-03-01", "Valid"),
])
def test_certificate_validity(result, start, expiry, status, monkeypatch):
    monkeypatch.delenv("HSE_INSPECTION_REMINDER_DAYS", raising=False)
    row = SimpleNamespace(module="inspections", event_date=date(2026, 12, 1),
                          data=dict(result=result, valid_from=start, expiry_date=expiry))
    assert visible_status(row, date(2026, 12, 17)) == status


@pytest.mark.asyncio
async def test_equipment_numbers_wait_for_a_concurrent_registration():
    if os.getenv("WAREHUB_HSE_LOCAL_TEST") != "1":
        pytest.skip("Opt in to the rollback-only local PostgreSQL test")
    settings = get_settings()
    target = make_url(settings.database_url)
    assert (settings.environment, target.host, target.port or 5432, target.database) == ("local", "127.0.0.1", 5432, "ams_business")
    engine = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(engine)
    category = "T" + uuid4().hex[:10].upper()
    try:
        async with sessions() as first, sessions() as second:
            assert (await next_tracking_id(first, category)).endswith("-0001")
            waiting = asyncio.create_task(next_tracking_id(second, category))
            # The second registration cannot take a number until the first one is settled.
            done, _ = await asyncio.wait({waiting}, timeout=1)
            assert not done
            await first.rollback()
            assert (await waiting).endswith("-0001")
            assert (await next_tracking_id(second, category)).endswith("-0002")
            await second.rollback()
    finally:
        await engine.dispose()
