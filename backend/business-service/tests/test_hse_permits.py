from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile
from uuid import UUID, uuid4
from json import dumps
from typing import get_args

import cv2
import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.business_time import ist_today
from app.common.persistence.models import NotificationModel
from app.config.settings import get_settings
from app.database.base import Base
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.hse.models import (
    HseAttachment, HseEquipmentCategory, HseEquipmentCounter, HseMasterData, HseRecord, PermitImage, PermitTemplate, WorkPermit, WorkPermitHistory,
)
from app.modules.hse.reminders import generate_inspection_reminders
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.modules.hse.phase2 import router as register_router
from app.modules.hse.router import Action, Status, _available_actions, _read, _status, _write, router
from app.security.dependencies import CurrentUser, get_current_user
from app.security.system_admin_scope import permits_head_admin_request, permits_safety_engineer_request

DEMO_PERMIT_TYPES = {
    "COLD_WORK": "Cold Work Permit",
    "WORK_AT_HEIGHT": "Work at Height Permit",
    "HOT_WORK": "Hot Work Permit",
    "LIFTING": "Lifting Work Permit",
    "LOTO": "Energy Isolation / LOTO Permit",
    "ENERGIZED_ELECTRICAL": "Energized Electrical Work Permit",
}


ACTIONER_ID = uuid4()
PNG = b"\x89PNG\r\n\x1a\nfixture"
# Everything a permit needs before it can be submitted.
COMPLETE = dict(actioner_id=str(ACTIONER_ID), contractor_company="Fixture", zone="Fixture", area="Fixture",
                associated_equipment="Fixture", required_ppe="Fixture", supervisor_name="Fixture",
                requester_name="Fixture", requester_designation="Fixture")


def images():
    return [("images", ("site.png", PNG, "image/png")), ("signature", ("signature.png", PNG, "image/png"))]


def staff(role, account_id=None, permissions=(), username="fixture"):
    return CurrentUser(subject="fixture", username=username, roles=[role], permissions=list(permissions), raw_claims={},
                       staff_account_id=str(account_id or uuid4()), session_id=str(uuid4()))


@pytest.mark.parametrize("path", [
    "/api/storage/putaway-tasks", "/api/receiving/grn", "/api/gate/asns", "/api/v1/admin/users", "/api/v1/reports/catalog",
])
def test_safety_session_has_no_wms_access(path):
    assert not permits_safety_engineer_request(path, "GET")
    assert not permits_safety_engineer_request(path, "POST")


def test_hse_monitoring_and_write_authorization():
    path = "/api/v1/hse/permits"
    assert permits_safety_engineer_request(path, "POST")
    assert permits_safety_engineer_request("/api/v1/auth/refresh", "POST")
    assert permits_head_admin_request(path, "GET")
    assert not permits_head_admin_request(path, "POST")
    assert _read(staff("HEAD_ADMIN")).roles == ["HEAD_ADMIN"]
    assert _write(staff("SAFETY_ENGINEER")).roles == ["SAFETY_ENGINEER"]
    with pytest.raises(HTTPException, match="read-only"):
        _write(staff("HEAD_ADMIN"))
    with pytest.raises(HTTPException, match="requires"):
        _read(staff("WAREHOUSE_MANAGER"))


def test_expired_permits_cannot_transition_and_creators_cannot_approve():
    start = datetime.now(timezone.utc)
    creator_id = uuid4()
    permit = WorkPermit(created_by_id=creator_id, status="Pending Approval",
                        starts_at=start, ends_at=start + timedelta(hours=1))
    creator = staff("SAFETY_ENGINEER", creator_id)
    reviewer = staff("SAFETY_ENGINEER")
    assert _available_actions(permit, creator, start) == []
    assert _available_actions(permit, reviewer, start) == []
    assert _available_actions(permit, staff("HEAD_ADMIN"), start) == []
    permit.status = "Active"
    assert _status(permit, permit.ends_at) == "Expired"
    assert _available_actions(permit, reviewer, permit.ends_at) == []
    permit.status = "Closed"
    assert _status(permit, permit.ends_at) == "Closed"


@pytest.fixture
async def permit_api(monkeypatch):
    monkeypatch.setattr(get_settings(), "hse_permit_approver_ids", "actioner")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[
            model.__table__ for model in (PermitTemplate, WorkPermit, WorkPermitHistory, SystemAuditLogModel,
                                              HseRecord, HseAttachment, NotificationModel, PermitImage,
                                              HseMasterData, HseEquipmentCounter, HseEquipmentCategory,
                                              UserAccountModel)
        ])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    owner_id = uuid4()
    grants = ("hse:permit:approve", "hse:permit:issue", "hse:sop:review")
    users = {
        "owner": staff("SAFETY_ENGINEER", owner_id, grants, "owner"),
        "reviewer": staff("SAFETY_ENGINEER", ACTIONER_ID, grants, "reviewer"),
        "engineer": staff("SAFETY_ENGINEER"),
        "head": staff("HEAD_ADMIN", permissions=grants),
    }
    checks = [{"id": "1", "question": "Demo check", "mandatory": True}]
    async with sessions.begin() as db:
        db.add_all(PermitTemplate(code=code, name=name, checks=checks, demo_only=True)
                   for code, name in DEMO_PERMIT_TYPES.items())

    async with sessions.begin() as db:
        db.add_all(HseEquipmentCategory(name=name, name_key=name.casefold(), code=code, created_by="system")
                   for code, name in (("LFT", "Lifting Equipment"), ("MCH", "Machinery")))
        db.add(UserAccountModel(id=ACTIONER_ID, username="reviewer", employee_id="actioner", full_name="A. Reviewer",
                                email="reviewer@example.invalid", role="SAFETY_ENGINEER", password_hash="unusable"))
        template = await db.get(PermitTemplate, "HOT_WORK")
        template.field_schema = {"fields": [{"id": "fire_watch", "label": "Fire watch", "kind": "text"}]}

    async def seed(status, *, expired=False, permit_type="COLD_WORK", demo_only=True):
        starts = now if status in ("Draft", "Returned for Correction") else now - timedelta(hours=2)
        async with sessions.begin() as db:
            row = WorkPermit(
                number=f"DEMO-{uuid4().hex}", permit_type=permit_type,
                template_name=DEMO_PERMIT_TYPES[permit_type],
                status=status, checks=checks, responses={"1": "Yes"}, description="Fixture",
                location="Fixture", responsible_person="Fixture", worker_count=1,
                starts_at=starts, ends_at=now + timedelta(hours=-1 if expired else 1),
                remarks="", created_by_id=owner_id, created_by="owner", requester_declaration=True,
                demo_only=demo_only, **{**COMPLETE, "actioner_id": ACTIONER_ID},
            )
            db.add(row)
            await db.flush()
            db.add_all(PermitImage(permit_id=row.id, purpose=purpose, name="fixture.png", media_type="image/png",
                                   content=PNG) for purpose in ("site", "signature"))
            return f"/api/v1/hse/permits/{row.id}"

    async def auth(request: Request):
        return users[request.headers["x-fixture-user"]]

    async def uow():
        async with sessions.begin() as db:
            unit = UnitOfWork()
            unit.session = db
            yield unit

    app = FastAPI()
    app.include_router(router)
    app.include_router(register_router)
    app.dependency_overrides.update({get_current_user: auth, get_uow: uow})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
            yield client, seed, now
    finally:
        await engine.dispose()


@pytest.mark.parametrize("state", get_args(Status))
async def test_transition_matrix(permit_api, state):
    client, seed, _ = permit_api
    expected = {
        "Draft": {"submit": "Submitted", "cancel": "Cancelled"},
        "Submitted": {"review": "Under Review", "reject": "Rejected", "return": "Returned for Correction"},
        "Under Review": {"approve": "Approved", "reject": "Rejected", "return": "Returned for Correction"},
        "Pending Approval": {"approve": "Approved", "reject": "Rejected"},
        "Returned for Correction": {"submit": "Submitted", "cancel": "Cancelled"},
        "Active": {"suspend": "Suspended", "completion_review": "Completion Review"},
        "Suspended": {"completion_review": "Completion Review", "cancel": "Cancelled"},
        "Completion Review": {"close": "Closed"},
    }.get(state, {})
    for actor in ("owner", "reviewer", "engineer", "head"):
        headers = {"x-fixture-user": actor}
        permitted = set()
        for action in get_args(Action):
            denied = (
                actor == "head" or action in {"authorize", "activate", "resume"}
                or (action in {"submit", "cancel"} and actor != "owner")
                or (action in {"review", "approve", "reject", "return"} and actor != "reviewer")
            )
            path = await seed(state)
            before = (await client.get(path, headers=headers)).json()
            response = await client.post(f"{path}/transition", headers=headers, json={"action": action, "note": "Fixture"})
            status = 403 if denied else 200 if action in expected else 409
            assert response.status_code == status, (state, actor, action, response.text)
            assert (action in before["actions"]) == (status == 200)
            if status == 200:
                permitted.add(action)
                assert response.json()["status"] == expected[action]
                assert response.json()["history"][0]["to_status"] == expected[action]
            else:
                after = (await client.get(path, headers=headers)).json()
                assert after["status"] == state and after["history"] == []
        assert set(before["actions"]) - {"edit"} == permitted


async def test_isolated_permit_lifecycle(permit_api):
    client, seed, now = permit_api
    owner = {"x-fixture-user": "owner"}
    reviewer = {"x-fixture-user": "reviewer"}
    form = dict(permit_type="COLD_WORK", description="Fixture", location="Fixture", responsible_person="Fixture",
                worker_count=1, starts_at=(now - timedelta(minutes=1)).isoformat(),
                ends_at=(now + timedelta(hours=1)).isoformat(), requester_declaration=True, responses={}, **COMPLETE)
    created = await client.post("/api/v1/hse/permits", headers=owner, data={"permit": dumps(form)}, files=images())
    assert created.status_code == 201, created.text
    path = f"/api/v1/hse/permits/{created.json()['id']}"

    async def move(path, action, actor=reviewer, note=""):
        return await client.post(f"{path}/transition", headers=actor, json={"action": action, "note": note})

    assert (await move(path, "submit", owner)).status_code == 422
    form["responses"] = {"1": {"answer": "Yes"}}
    assert (await client.patch(path, headers=owner, data={"permit": dumps(form)})).status_code == 200
    assert (await move(path, "submit", owner)).json()["status"] == "Submitted"
    assert (await move(path, "review")).json()["status"] == "Under Review"
    assert (await move(path, "approve", owner)).status_code == 403
    approved = (await move(path, "approve")).json()
    assert approved["status"] == "Approved" and approved["approved_by"] == "reviewer"
    assert [entry["action"] for entry in approved["history"]] == ["submit", "review", "approve"]
    assert approved["demo_only"] is True
    assert (await move(path, "authorize")).status_code == 403
    assert (await move(await seed("Authorized Issue"), "activate")).status_code == 403

    active = await seed("Active")
    assert (await move(active, "suspend")).status_code == 422
    assert (await move(active, "close")).status_code == 409
    assert (await move(active, "suspend", note="Fixture hold")).json()["status"] == "Suspended"
    assert (await move(active, "resume")).status_code == 403
    assert (await move(active, "completion_review")).json()["status"] == "Completion Review"
    assert (await move(active, "close")).json()["status"] == "Closed"
    expired = await seed("Suspended", expired=True)
    assert (await client.get(expired, headers=reviewer)).json()["status"] == "Expired"
    assert (await move(expired, "completion_review")).status_code == 409
    legacy = await client.get("/api/v1/hse/permits?status=Pending%20Approval", headers=reviewer)
    assert legacy.status_code == 200


@pytest.mark.parametrize("permit_type", DEMO_PERMIT_TYPES)
async def test_each_demo_template_remains_non_issuable(permit_api, permit_type):
    client, seed, _ = permit_api
    path = await seed("Approved", permit_type=permit_type)
    reviewer = {"x-fixture-user": "reviewer"}
    detail = (await client.get(path, headers=reviewer)).json()
    assert detail["demo_only"] is True
    assert "authorize" not in detail["actions"]
    response = await client.post(f"{path}/transition", headers=reviewer,
                                 json={"action": "authorize", "note": "fixture"})
    assert response.status_code == 403


@pytest.mark.parametrize("query", ["", "?snapshot=true", "?module=permits", "?attention=Expired"])
async def test_reports_load_when_permits_exist(permit_api, query):
    client, seed, _ = permit_api
    await seed("Active")
    await seed("Active", expired=True)
    for actor in ("owner", "head"):
        response = await client.get(f"/api/v1/hse/reports{query}", headers={"x-fixture-user": actor})
        assert response.status_code == 200, response.text
        assert response.json()["metrics"]["permits:Expired"] == 1


async def test_permit_specific_fields_are_saved_and_reported(permit_api):
    client, _, now = permit_api
    owner = {"x-fixture-user": "owner"}
    form = dict(permit_type="HOT_WORK", description="Fixture", location="Fixture", responsible_person="Fixture",
                worker_count=1, starts_at=now.isoformat(), ends_at=(now + timedelta(hours=1)).isoformat(),
                responses={"1": "Yes"}, requester_declaration=True, field_values={"fire_watch": "A. Fixture"}, **COMPLETE)
    created = await client.post("/api/v1/hse/permits", headers=owner, data={"permit": dumps(form)}, files=images())
    assert created.status_code == 201, created.text
    path = f"/api/v1/hse/permits/{created.json()['id']}"
    detail = (await client.get(path, headers=owner)).json()
    assert detail["field_values"] == [{"id": "fire_watch", "label": "Fire watch", "value": "A. Fixture"}]
    assert detail["responses"] == {"1": "Yes"} and detail["requester_signed_by"] == "owner"
    form["field_values"] = {"rescue_plan": "Wrong type"}
    assert (await client.patch(path, headers=owner, data={"permit": dumps(form)})).status_code == 422
    assert (await client.post(f"{path}/transition", headers=owner, json={"action": "submit"})).status_code == 200
    attention = (await client.get("/api/v1/hse/reports?module=permits", headers=owner)).json()["attention"]
    assert [item["reason"] for item in attention] == ["Permit awaiting review"]


def test_configured_approver_can_review_but_not_their_own_permit(monkeypatch):
    now = datetime.now(timezone.utc)
    creator_id = uuid4()
    permit = WorkPermit(created_by_id=creator_id, status="Submitted", starts_at=now, ends_at=now + timedelta(hours=1))
    reviewer = staff("SAFETY_ENGINEER")
    assert _available_actions(permit, reviewer, now) == []
    monkeypatch.setattr(get_settings(), "hse_permit_approver_ids", "other, fixture")
    assert _available_actions(permit, reviewer, now) == ["review", "reject", "return"]
    assert _available_actions(permit, staff("SAFETY_ENGINEER", creator_id), now) == []
    assert _available_actions(permit, staff("HEAD_ADMIN"), now) == []


async def test_sop_return_and_full_attendance(permit_api):
    client, _, _ = permit_api
    owner, reviewer = {"x-fixture-user": "owner"}, {"x-fixture-user": "reviewer"}
    today = datetime.now(timezone.utc).date().isoformat()

    def payload(data, **extra):
        return {"payload": dumps(dict(title="Fixture", location="Fixture", event_date=today, data=data, **extra)), "purpose": "sop"}

    data = {"category": "Fixture", "description": "Fixture", "version": "1", "review_date": "2099-01-01", "owner": "Fixture"}
    sop = (await client.post("/api/v1/hse/registers/sops", headers=owner, data=payload(data),
                             files={"files": ("first.pdf", b"%PDF-1", "application/pdf")})).json()
    path = f"/api/v1/hse/records/{sop['id']}"

    async def move(status, actor, remarks=""):
        return await client.post(f"{path}/transition", headers=actor, json={"status": status, "remarks": remarks})

    assert (await move("Under Review", owner)).status_code == 200
    assert (await client.get(path, headers=reviewer)).json()["return_status"] == "Draft"
    assert (await move("Draft", owner, "Own document")).status_code == 403
    assert (await move("Draft", reviewer)).status_code == 422
    assert (await move("Draft", reviewer, "Wrong PDF")).json()["status"] == "Draft"
    edited = await client.patch(path, headers=owner, data=payload(data),
                                files={"files": ("second.pdf", b"%PDF-2", "application/pdf")})
    assert [item["name"] for item in edited.json()["attachments"]] == ["second.pdf"], edited.text
    assert (await move("Under Review", owner)).status_code == 200
    assert (await move("Approved", reviewer, "Checked")).json()["status"] == "Approved"

    roster = [dict(reference=f"W-{index}", name="N" * 180, status="Present", assessment="A" * 180) for index in range(200)]
    training = {"category": "Fixture", "trainer": "Fixture", "duration": 30}
    saved = await client.post("/api/v1/hse/registers/training", headers=owner,
                              data=payload(training, status="Completed", attendance=roster))
    assert saved.status_code == 201 and len(saved.json()["attendance"]) == 200, saved.text


async def test_alerts_are_ranked_dated_and_counted(permit_api):
    client, seed, _ = permit_api
    owner = {"x-fixture-user": "owner"}
    await seed("Submitted")
    await seed("Active", expired=True)
    data = {"type": "Unsafe Act", "time": "10:00", "description": "Fixture", "reported_by": "Fixture"}
    for severity, target in (("Low", "2020-01-01"), ("Critical", None), ("Low", None)):
        body = dict(title=severity, location="Fixture", event_date="2020-01-01",
                    data={**data, "severity": severity, "target_date": target})
        assert (await client.post("/api/v1/hse/registers/observations", headers=owner,
                                  data={"payload": dumps(body)})).status_code == 201
    snapshot = (await client.get("/api/v1/hse/reports?snapshot=true", headers=owner)).json()["snapshot"]
    assert [(item["level"], item["reason"], bool(item["due"])) for item in snapshot["attention"]] == [
        ("critical", "Closure overdue", True), ("critical", "Critical severity case open", False),
        ("warning", "Expired", True), ("review", "Permit awaiting review", True),
    ]
    assert snapshot["alert_counts"] == {"critical": 2, "warning": 1, "review": 1}
    assert snapshot["alerts_by_module"]["permits"] == {"critical": 0, "warning": 1, "review": 1}


def permit_form(now, **changes):
    return dict(dict(permit_type="COLD_WORK", description="Fixture", location="Fixture", responsible_person="Fixture",
                     worker_count=1, starts_at=now.isoformat(), ends_at=(now + timedelta(hours=1)).isoformat(),
                     requester_declaration=True, responses={"1": "Yes"}, **COMPLETE), **changes)


@pytest.mark.parametrize("start,length,expected", [
    (timedelta(0), timedelta(hours=9), 201),
    (timedelta(0), timedelta(hours=9, seconds=1), 422),
    (timedelta(days=2), timedelta(hours=9), 201),
    (timedelta(days=2), timedelta(hours=10), 422),
    (timedelta(minutes=-10), timedelta(hours=1), 422),
    (timedelta(0), timedelta(0), 422),
])
async def test_permit_window_is_limited_to_nine_hours_from_now(permit_api, start, length, expected):
    client, _, now = permit_api
    begins = now + start
    form = permit_form(now, starts_at=begins.isoformat(), ends_at=(begins + length).isoformat())
    response = await client.post("/api/v1/hse/permits", headers={"x-fixture-user": "owner"}, data={"permit": dumps(form)})
    assert response.status_code == expected, response.text


async def test_submission_needs_every_required_field_image_and_signature(permit_api):
    client, _, now = permit_api
    owner = {"x-fixture-user": "owner"}
    form = permit_form(now, zone="", contractor_company="")
    created = await client.post("/api/v1/hse/permits", headers=owner, data={"permit": dumps(form)})
    path = f"/api/v1/hse/permits/{created.json()['id']}"

    async def submit():
        return await client.post(f"{path}/transition", headers=owner, json={"action": "submit"})

    refused = await submit()
    assert refused.status_code == 422
    for label in ("Contractor Name", "Zone", "Image of the work area", "Requester signature"):
        assert label in refused.json()["detail"]
    data = {"permit": dumps(permit_form(now))}
    bad = await client.patch(path, headers=owner, data=data, files=[("signature", ("s.pdf", b"%PDF-1", "application/pdf"))])
    assert bad.status_code == 422
    saved = await client.patch(path, headers=owner, data=data, files=images())
    assert saved.status_code == 200, saved.text
    stored = saved.json()["images"]
    assert sorted(item["purpose"] for item in stored) == ["signature", "site"]
    file = await client.get(f"{path}/images/{stored[0]['id']}", headers=owner)
    assert file.content == PNG and file.headers["content-type"] == "image/png"
    assert (await submit()).json()["status"] == "Submitted"


async def test_actioner_is_authorised_and_both_sides_are_notified(permit_api):
    client, _, now = permit_api
    owner, reviewer = {"x-fixture-user": "owner"}, {"x-fixture-user": "reviewer"}
    options = (await client.get("/api/v1/hse/permits/actioners", headers=owner)).json()
    assert [item["name"] for item in options] == ["A. Reviewer"]
    assert (await client.get("/api/v1/hse/permits/actioners", headers=reviewer)).json() == []
    unknown = await client.post("/api/v1/hse/permits", headers=owner,
                                data={"permit": dumps(permit_form(now, actioner_id=str(uuid4())))})
    assert unknown.status_code == 422
    created = await client.post("/api/v1/hse/permits", headers=owner, data={"permit": dumps(permit_form(now))}, files=images())
    path = f"/api/v1/hse/permits/{created.json()['id']}"

    async def notices(headers):
        return [item["message"] for item in (await client.get("/api/v1/hse/reports", headers=headers)).json()["permit_notices"]]

    assert (await client.post(f"{path}/transition", headers=owner, json={"action": "submit"})).status_code == 200
    assert len(await notices(reviewer)) == 1 and await notices(owner) == []
    returned = await client.post(f"{path}/transition", headers=reviewer, json={"action": "return", "note": "Add PPE"})
    assert returned.json()["status"] == "Returned for Correction"
    assert "Add PPE" in (await notices(owner))[0]


async def test_approved_checklist_releases_the_full_lifecycle(permit_api, monkeypatch):
    client, seed, now = permit_api
    owner, reviewer = {"x-fixture-user": "owner"}, {"x-fixture-user": "reviewer"}
    approve = "/api/v1/hse/templates/COLD_WORK/approve"
    assert (await client.post(f"{approve}?version=1", headers=reviewer)).status_code == 403
    monkeypatch.setattr(get_settings(), "hse_template_approver_ids", "fixture")
    assert (await client.post(f"{approve}?version=1", headers=reviewer)).status_code == 409

    # Submitted before the checklist was approved, so it can never be issued.
    earlier = await seed("Approved")
    from app.modules.hse.checklists import CHECKLISTS
    async for unit in client._transport.app.dependency_overrides[get_uow]():
        template = await unit.session.get(PermitTemplate, "COLD_WORK")
        template.version, template.checks = 2, CHECKLISTS["COLD_WORK"]["checks"]
    assert (await client.post(f"{approve}?version=2", headers=reviewer)).json()["demo_only"] is False
    assert (await client.post(f"{earlier}/transition", headers=reviewer, json={"action": "authorize"})).status_code == 403

    answers = {check["id"]: "Yes" for check in CHECKLISTS["COLD_WORK"]["checks"]}
    unanswered = {key: value for key, value in answers.items() if key != "4"}
    created = await client.post("/api/v1/hse/permits", headers=owner, files=images(),
                                data={"permit": dumps(permit_form(now, responses=unanswered))})
    path = f"/api/v1/hse/permits/{created.json()['id']}"
    assert created.json()["demo_only"] is False

    async def move(action, actor=reviewer):
        return await client.post(f"{path}/transition", headers=actor, json={"action": action, "note": "Fixture"})

    assert "every checklist item" in (await move("submit", owner)).json()["detail"]
    assert (await client.patch(path, headers=owner, data={"permit": dumps(permit_form(now, responses=answers))})).status_code == 200
    for action, actor, status in (
        ("submit", owner, "Submitted"), ("review", reviewer, "Under Review"), ("approve", reviewer, "Approved"),
        ("authorize", reviewer, "Authorized Issue"), ("activate", reviewer, "Active"),
        ("completion_review", owner, "Completion Review"), ("close", reviewer, "Closed"),
    ):
        if action == "authorize":
            assert (await move(action, owner)).status_code == 403
        response = await move(action, actor)
        assert response.status_code == 200 and response.json()["status"] == status, (action, response.text)


async def test_dashboard_counts_match_the_records(permit_api):
    client, seed, _ = permit_api
    for status, kind, expired in (("Active", "HOT_WORK", False), ("Active", "HOT_WORK", False), ("Active", "HOT_WORK", True),
                                  ("Closed", "HOT_WORK", False), ("Submitted", "LIFTING", False)):
        await seed(status, permit_type=kind, expired=expired)
    for module, data in (("near-misses", {"time": "10:00", "description": "F", "consequences": "F", "severity": "Low"}),
                         ("toolbox", {"time": "10:00", "trainer": "F", "department": "F", "duration": 10, "points": "F"})):
        body = dict(title="Fixture", location="Fixture", event_date="2020-01-01", data=data)
        assert (await client.post(f"/api/v1/hse/registers/{module}", headers={"x-fixture-user": "owner"},
                                  data={"payload": dumps(body)})).status_code == 201
    snapshot = (await client.get("/api/v1/hse/reports?snapshot=true", headers={"x-fixture-user": "owner"})).json()["snapshot"]
    assert snapshot["permits_by_type"] == {
        "Hot Work Permit": {"Active": 2, "Expired": 1, "Closed": 1}, "Lifting Work Permit": {"Submitted": 1}}
    assert (snapshot["metrics"]["near-misses"], snapshot["metrics"]["toolbox:Completed"]) == (1, 1)


async def test_master_data_is_managed_by_safety_engineers(permit_api):
    client, _, _ = permit_api
    owner, head = {"x-fixture-user": "owner"}, {"x-fixture-user": "head"}
    url = "/api/v1/hse/master-data"

    async def add(kind, name, parent="", headers=owner):
        return await client.post(url, headers=headers, json=dict(kind=kind, name=name, parent=parent))

    assert (await add("contractor", "Fixture", headers=head)).status_code == 403
    assert (await add("area", "Bay 1", "Zone A")).status_code == 422
    zone = await add("zone", "Zone A")
    area = await add("area", "Bay 1", "Zone A")
    assert (zone.status_code, area.status_code) == (201, 201)
    assert (await add("zone", " zone  a ")).status_code == 409
    listed = (await client.get(url, headers=head)).json()
    assert [item["parent"] for item in listed["area"]] == ["Zone A"] and listed["contractor"] == []
    assert (await client.delete(f"{url}/{zone.json()['id']}", headers=owner)).status_code == 409
    for entry in (area, zone):
        assert (await client.delete(f"{url}/{entry.json()['id']}", headers=owner)).status_code == 204
    assert (await client.get(url, headers=owner)).json()["zone"] == []
    assert (await add("zone", "Zone A")).status_code == 201


async def test_site_documents_include_only_published_sops(permit_api):
    client, _, _ = permit_api
    owner, head = {"x-fixture-user": "owner"}, {"x-fixture-user": "head"}
    assert (await client.get("/api/v1/hse/site-documents.zip", headers=owner)).status_code == 404
    async for unit in client._transport.app.dependency_overrides[get_uow]():
        for number, status, access in (("SOP-1", "Published", "HSE monitoring"), ("SOP-2", "Draft", None),
                                       ("SOP-3", "Published", "Confidential")):
            row = HseRecord(id=uuid4(), number=number, module="sops", title="F", location="F", event_date=date(2020, 1, 1),
                            status=status, data={"access": access} if access else {}, created_by="owner")
            unit.session.add(row)
            await unit.session.flush()
            unit.session.add(HseAttachment(record_id=row.id, name="sop.pdf", media_type="application/pdf",
                                           purpose="sop", content=b"%PDF-1"))
    for headers, names in ((owner, {"SOP-1-sop.pdf", "SOP-3-sop.pdf"}), (head, {"SOP-1-sop.pdf"})):
        assert (await client.get("/api/v1/hse/site-documents", headers=headers)).json()["count"] == len(names)
        archive = await client.get("/api/v1/hse/site-documents.zip", headers=headers)
        assert set(ZipFile(BytesIO(archive.content)).namelist()) == names


async def test_expiry_alerts_for_expired_5_25_and_60_day_certificates(permit_api):
    client, _, _ = permit_api
    today = date(2026, 6, 1)
    overrides = client._transport.app.dependency_overrides

    async def run(day):
        async for unit in overrides[get_uow]():
            count = await generate_inspection_reminders(unit.session, day)
        return count

    async for unit in overrides[get_uow]():
        for days in (-1, 5, 25, 60):
            equipment = HseRecord(id=uuid4(), number=f"EQ-{days}", module="equipment", title="F", location="F",
                                  event_date=today, status="Active", data={}, created_by="owner")
            unit.session.add(equipment)
            await unit.session.flush()
            unit.session.add(HseRecord(number=f"INSP{days}", module="inspections", title="Load test", location="F",
                                       event_date=today - timedelta(days=90), status="Valid", related_id=equipment.id,
                                       data={"result": "Passed", "expiry_date": (today + timedelta(days=days)).isoformat()},
                                       created_by="owner"))
    # Two roles are notified for each certificate that is expired or inside a threshold.
    assert await run(today) == 6
    async for unit in overrides[get_uow]():
        messages = {row.message for row in await unit.session.scalars(select(NotificationModel))}
    assert len(messages) == 3 and any("INSP-1 expired" in item for item in messages)
    assert not any("INSP60" in item for item in messages)
    assert await run(today) == 0
    # The 25-day certificate reaches the 15-day threshold even when day 15 itself was missed.
    assert await run(today + timedelta(days=12)) == 2 + 2


async def test_equipment_tracking_ids_are_unique_permanent_and_never_reused(permit_api):
    client, _, _ = permit_api
    owner = {"x-fixture-user": "owner"}

    async def save(category, record_id=None, **extra):
        body = dict(title="Crane", location="Bay 1", event_date="2026-01-01",
                    data={"category": category, "responsible": "Safety"}, **extra)
        url = f"/api/v1/hse/records/{record_id}" if record_id else "/api/v1/hse/registers/equipment"
        return await client.request("PATCH" if record_id else "POST", url, headers=owner, data={"payload": dumps(body)})

    rows = [(await save(category)).json() for category in
            ("Lifting Equipment", "Lifting Equipment", "Machinery", "Lifting Equipment")]
    assert [row["number"] for row in rows] == ["CHK-EQ-LFT-0001", "CHK-EQ-LFT-0002", "CHK-EQ-MCH-0001", "CHK-EQ-LFT-0003"]
    for category in ("Cranes", "lifting equipment", ""):
        assert (await save(category)).status_code == 422
    # Changing the category keeps the ID, and the ID itself is not an accepted input.
    edited = await save("Machinery", rows[3]["id"])
    assert (edited.status_code, edited.json()["number"]) == (200, "CHK-EQ-LFT-0003")
    assert (await save("Lifting Equipment", rows[0]["id"], number="CHK-EQ-LFT-9999")).status_code == 422
    async for unit in client._transport.app.dependency_overrides[get_uow]():
        await unit.session.delete(await unit.session.get(HseRecord, UUID(rows[3]["id"])))
    assert (await save("Lifting Equipment")).json()["number"] == "CHK-EQ-LFT-0004"
    with pytest.raises(IntegrityError):
        async for unit in client._transport.app.dependency_overrides[get_uow]():
            unit.session.add(HseRecord(number="CHK-EQ-LFT-0001", module="equipment", title="F", location="F",
                                       event_date=date(2026, 1, 1), status="Active", data={}, created_by="owner"))
            await unit.session.flush()


async def test_equipment_qr_round_trip_and_label_details(permit_api):
    client, _, _ = permit_api
    owner = {"x-fixture-user": "owner"}
    rows = []
    for title in ("Crane", "Forklift"):
        body = dict(title=title, location="Bay 1", event_date="2026-01-01", data={"category": "Lifting Equipment", "responsible": "Safety"})
        rows.append((await client.post("/api/v1/hse/registers/equipment", headers=owner, data={"payload": dumps(body)})).json())
    async def lookup(payload):
        return await client.get("/api/v1/hse/equipment-qr", headers=owner, params={"payload": payload})

    for row in rows:
        assert row["qr"] == row["number"]
        symbol = cv2.QRCodeEncoder.create().encode(row["qr"])
        image = cv2.resize(cv2.copyMakeBorder(symbol, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255), None, fx=8, fy=8,
                           interpolation=cv2.INTER_NEAREST)
        decoded = cv2.QRCodeDetector().detectAndDecode(image)[0]
        assert decoded == row["number"]
        assert (await lookup(decoded)).json()["id"] == row["id"]
        # Labels printed before this change hold the record ID.
        assert (await lookup("WAREHUB:HSE:EQUIPMENT:" + row["id"])).json()["id"] == row["id"]
    for payload in ("CHK-EQ-LFT-9999", "WAREHUB:HSE:EQUIPMENT:x"):
        assert (await lookup(payload)).status_code == 404

    page = (await client.get("/api/v1/hse/registers/equipment", headers=owner)).json()["items"]
    assert {row["title"]: row["category"] for row in page} == {"Crane": "Lifting Equipment", "Forklift": "Lifting Equipment"}


async def test_scanned_equipment_shows_the_worst_current_inspection_result(permit_api, monkeypatch):
    client, _, _ = permit_api
    monkeypatch.setenv("HSE_INSPECTION_REMINDER_DAYS", "30,15,7,1,0")
    owner, today = {"x-fixture-user": "owner"}, ist_today()
    body = dict(title="Crane", location="Bay 1", event_date="2026-01-01", data={"category": "Lifting Equipment", "responsible": "Safety"})
    row = (await client.post("/api/v1/hse/registers/equipment", headers=owner, data={"payload": dumps(body)})).json()

    async def tpi(*inspection):
        if inspection:
            title, age, result, days = inspection
            expiry = (today + timedelta(days=days)).isoformat() if days is not None else None
            async for unit in client._transport.app.dependency_overrides[get_uow]():
                unit.session.add(HseRecord(number=uuid4().hex, module="inspections", title=title, location="Bay 1", status="Valid",
                    event_date=today - timedelta(days=age), related_id=UUID(row["id"]), created_by="owner",
                    data={"result": result, "expiry_date": expiry}))
        result = (await client.get("/api/v1/hse/equipment-qr", headers=owner, params={"payload": row["qr"]})).json()["tpi"]
        return result["status"], result["title"], result["days"]

    assert await tpi() == ("Not inspected", None, None)
    assert await tpi("Load test", 90, "Passed", 200) == ("Valid", "Load test", 200)
    assert await tpi("Brake test", 80, "Passed", 12) == ("Expiring Soon", "Brake test", 12)
    assert await tpi("Rope test", 70, "Passed", -3) == ("Expired", "Rope test", -3)
    assert await tpi("Load test", 60, "Failed", None) == ("Failed", "Load test", None)
    # Passing again clears the failure, and an unfinished inspection changes nothing.
    assert await tpi("Load test", 50, "Passed", 300) == ("Expired", "Rope test", -3)
    assert await tpi("Rope test", 40, "Passed", 300) == ("Expiring Soon", "Brake test", 12)
    assert await tpi("Brake test", 30, "Pending", None) == ("Expiring Soon", "Brake test", 12)
    assert await tpi("Brake test", 20, "Passed", 300) == ("Valid", "Brake test", 300)


async def test_equipment_categories_are_managed_by_the_head_admin(permit_api):
    client, _, _ = permit_api
    owner, head = {"x-fixture-user": "owner"}, {"x-fixture-user": "head"}
    url = "/api/v1/hse/equipment-categories"

    async def change(code, /, **body):
        entry = next(item for item in (await client.get(url, headers=owner)).json() if item["code"] == code)
        return await client.patch(f"{url}/{entry['id']}", headers=head, json=body)

    async def equipment(category, record_id=None):
        body = dict(title="F", location="F", event_date="2026-01-01", data={"category": category, "responsible": "F"})
        return await client.request("PATCH" if record_id else "POST", headers=owner, data={"payload": dumps(body)},
                                    url=f"/api/v1/hse/records/{record_id}" if record_id else "/api/v1/hse/registers/equipment")

    assert (await client.post(url, headers=owner, json={"name": "Gauges", "code": "GAU"})).status_code == 403
    for code in ("G", "GA-U", "TOOLONG"):
        assert (await client.post(url, headers=head, json={"name": "Gauges", "code": code})).status_code == 422
    added = await client.post(url, headers=head, json={"name": " Pressure  gauges ", "code": "gau"})
    assert added.status_code == 201 and (added.json()["name"], added.json()["code"]) == ("Pressure gauges", "GAU")
    # An unused category can still be corrected.
    assert (await change("GAU", name="Gauges", code="GGE")).json()["in_use"] is False
    row = (await equipment("Gauges")).json()
    assert row["number"] == "CHK-EQ-GGE-0001"
    gauges = added.json()["id"]
    assert (await change("GGE", code="GAX")).status_code == 409
    assert (await change("GGE", name="Other gauges")).status_code == 409
    assert (await client.delete(f"{url}/{gauges}", headers=head)).status_code == 409
    assert (await change("GGE", active=False)).json()["active"] is False
    assert (await client.patch(f"{url}/{gauges}", headers=owner, json={"active": True})).status_code == 403
    # Deactivated: hidden from new equipment, kept by equipment that already has it.
    assert (await equipment("Gauges")).status_code == 422
    assert (await equipment("Gauges", row["id"])).status_code == 200
    fields = (await client.get("/api/v1/hse/registers", headers=owner)).json()["modules"]["equipment"]["fields"]
    field = next(item for item in fields if item["key"] == "category")
    assert (field["kind"], field["required"], field["options"], field["retired_options"]) == (
        "select", True, ["Lifting Equipment", "Machinery"], ["Gauges"])
    # The code stays in the issued ID, so it is still in use after the equipment moves.
    assert (await equipment("Machinery", row["id"])).json()["number"] == "CHK-EQ-GGE-0001"
    assert (await client.delete(f"{url}/{gauges}", headers=head)).status_code == 409
    spare = (await client.post(url, headers=head, json={"name": "Spare", "code": "SPR"})).json()["id"]
    assert (await client.delete(f"{url}/{spare}", headers=owner)).status_code == 403
    assert (await client.delete(f"{url}/{spare}", headers=head)).status_code == 204


async def test_category_names_and_codes_are_unique(permit_api):
    client, _, _ = permit_api
    for body in ({"name": "lifting equipment", "code": "ABC"}, {"name": "Cranes", "code": "lft"}):
        assert (await client.post("/api/v1/hse/equipment-categories", headers={"x-fixture-user": "head"}, json=body)).status_code == 409


def test_head_admin_can_write_only_equipment_categories():
    url = "/api/v1/hse/equipment-categories"
    entry = f"{url}/{uuid4()}"
    assert permits_head_admin_request(url, "POST")
    assert permits_head_admin_request(entry, "PATCH") and permits_head_admin_request(entry, "DELETE")
    for path, method in ((entry, "POST"), (url, "DELETE"), (entry + "/x", "PATCH"), ("/api/v1/hse/master-data", "POST"),
                         ("/api/v1/hse/registers/equipment", "POST"), (f"/api/v1/hse/records/{uuid4()}", "PATCH")):
        assert not permits_head_admin_request(path, method)
