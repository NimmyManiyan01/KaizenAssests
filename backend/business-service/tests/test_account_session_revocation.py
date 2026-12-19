from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.common.persistence.models import SupplierModel, SupplierUserModel
from app.config.settings import Settings
from app.database import session as database
from app.database.session import get_uow, UnitOfWork
from app.modules.admin.infrastructure.api.router import router as admin_router
from app.modules.admin.infrastructure.api.system_admin import router as system_admin_router
from app.modules.admin.infrastructure.api.supplier_team import head_router as supplier_primary_router, router as supplier_team_router
from app.modules.admin.infrastructure.api import supplier_team
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.assembly.infrastructure.api.router import router as assembly_router
from app.modules.assembly.infrastructure.persistence.models import AssemblyOrderModel, AssemblyProjectModel, AssemblyUnitModel, SiteEngineerUnitAssignmentModel
from app.modules.dispatch.infrastructure.api.router import router as dispatch_router
from app.modules.reporting.router import router as reporting_router
from app.security.system_admin_scope import permits_head_admin_request
from app.modules.warehouse.infrastructure.persistence.models import (
    StaffRefreshTokenModel, UserAccountModel, UserSessionModel, WarehouseModel,
)
from app.security import dependencies, router as auth
from app.security.passwords import hash_password


@dataclass
class SessionFixture:
    client: httpx.AsyncClient
    db: async_sessionmaker
    engine: any
    staff_id: UUID
    supplier_directory_id: UUID
    supplier_user_id: UUID


@pytest_asyncio.fixture
async def fixture(monkeypatch):
    settings = Settings(environment="test", staff_refresh_enabled=True)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionFactory", factory)

    async def test_uow():
        async with factory() as db:
            uow = UnitOfWork()
            uow.session = db
            yield uow

    app = FastAPI()
    app.dependency_overrides[get_uow] = test_uow
    app.include_router(auth.router, prefix="/auth")
    app.include_router(auth.router, prefix="/api/v1/auth")
    app.include_router(admin_router)
    app.include_router(system_admin_router)
    app.include_router(supplier_primary_router)
    app.include_router(supplier_team_router)
    app.include_router(reporting_router)
    app.include_router(assembly_router)
    app.include_router(dispatch_router)

    @app.get("/identity")
    async def identity(user: dependencies.CurrentUser = Depends(dependencies.get_current_user)):
        return {"roles": user.roles, "permissions": user.permissions}

    try:
        async with engine.begin() as connection:
            for model in (
                WarehouseModel, UserAccountModel, UserSessionModel, StaffRefreshTokenModel,
                SupplierModel, SupplierUserModel, SystemAuditLogModel,
            ):
                await connection.run_sync(model.__table__.create)
        async with factory() as db:
            password = hash_password("synthetic-password")
            staff = UserAccountModel(
                username="staff-test", employee_id="STAFF-TEST", email="staff@example.invalid",
                full_name="Test Staff", role="GRN", password_hash=password,
            )
            directory = UserAccountModel(
                username="supplier-test", employee_id="SUPPLIER-TEST", email="supplier@example.invalid",
                full_name="Test Supplier", role="SUPPLIER", password_hash=password,
                page_permissions={"/supplier-materials": "WRITE"},
            )
            organization = SupplierModel(
                supplier_name="Test Supplier", registered_company_name="Test Supplier Ltd",
                vendor_type="MANUFACTURER", industry="GENERAL", gstin="TEST-GSTIN", status="Pending",
            )
            supplier = SupplierUserModel(supplier=organization, username=directory.username, password_hash=password)
            db.add_all([staff, directory, supplier])
            await db.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            yield SessionFixture(client, factory, engine, staff.id, directory.id, supplier.id)
    finally:
        await engine.dispose()


ADMIN_HEADERS = {"X-User-Role": "ADMIN", "X-User-Id": "synthetic-admin"}


from app.modules.assembly.infrastructure.api.preassembly_qc import inspections

@pytest.mark.asyncio
async def test_site_manager_and_engineer_operate_with_persisted_sessions(fixture):
    async with fixture.engine.begin() as connection:
        for model in (AssemblyProjectModel, AssemblyUnitModel, SiteEngineerUnitAssignmentModel, AssemblyOrderModel):
            await connection.run_sync(model.__table__.create)
        await connection.run_sync(inspections.create)
    async with fixture.db() as db:
        manager = await db.get(UserAccountModel, fixture.staff_id)
        manager.role = "SITE_MANAGER"
        await db.commit()

    async def login(username):
        response = await fixture.client.post("/api/v1/auth/login", json={
            "username": username, "password": "synthetic-password",
        })
        assert response.status_code == 200, response.text
        return {"Authorization": "Bearer " + response.json()["token"]}

    site = "/api/v1/admin/site-hierarchy"
    assembly = "/api/v1/assembly"
    manager_headers = await login("staff-test")
    project = await fixture.client.post(f"{site}/projects", json={"name": "Test project"}, headers=manager_headers)
    assert project.status_code == 201, project.text
    units = []
    for number in range(3):
        unit = await fixture.client.post(
            f"{site}/projects/{project.json()['id']}/units",
            json={"unit_name": f"Unit {number}"}, headers=manager_headers,
        )
        assert unit.status_code == 201, unit.text
        units.append(unit.json())
    people = []
    for username, assigned in (("engineer-one", units[:2]), ("engineer-two", units[2:])):
        user = await fixture.client.post(f"{site}/engineers", json={
            "username": username, "full_name": username, "email": f"{username}@example.invalid",
            "password": "synthetic-password", "assembly_unit_ids": [unit["id"] for unit in assigned],
        }, headers=manager_headers)
        assert user.status_code == 201, user.text
        people.append(user.json())

    async with fixture.db() as db:
        for index, unit in enumerate(units):
            order = AssemblyOrderModel(order_number=f"TEST-{index}", product_name="Test product",
                                     status="MATERIAL_READY", traceability_required=True,
                                     created_by="fixture", assembly_unit_code=unit["code"])
            db.add(order)
            await db.flush()
            await db.execute(inspections.insert().values(
                id=str(uuid4()), request_id=str(uuid4()), issue_id=str(uuid4()),
                order_id=str(order.id), status="PASSED", inspector="fixture", inspector_id=str(uuid4()),
                created_at=datetime.now(timezone.utc), project_unit=unit["code"], results=[],
            ))
        await db.commit()

    first_headers = await login("engineer-one")
    second_headers = await login("engineer-two")
    for path in (
        f"{assembly}/orders/TEST-0/start-production", f"{assembly}/quality/inspect",
        "/api/dispatches/00000000-0000-0000-0000-000000000000/picking",
    ):
        denied = await fixture.client.post(path, json={}, headers=manager_headers)
        assert denied.status_code == 403, denied.text
    assert (await fixture.client.post(f"{site}/projects", json={"name": "Forbidden"}, headers=first_headers)).status_code == 403
    assert (await fixture.client.post(f"{assembly}/orders/TEST-2/start-production", headers=first_headers)).status_code == 404
    assert (await fixture.client.post("/api/dispatches/00000000-0000-0000-0000-000000000000/dispatch", headers=first_headers)).status_code == 403
    for index, headers in enumerate((first_headers, first_headers, second_headers)):
        response = await fixture.client.post(f"{assembly}/orders/TEST-{index}/start-production", headers=headers)
        assert response.status_code == 200, response.text
    monitor = await fixture.client.get(f"{assembly}/production/orders", headers=manager_headers)
    assert monitor.status_code == 200, monitor.text
    assert {row["assigned_operator"] for row in monitor.json()} == {"engineer-one", "engineer-two"}
    engineer_orders = await fixture.client.get(f"{assembly}/production/orders", headers=first_headers)
    assert {row["order_number"] for row in engineer_orders.json()} == {"TEST-0", "TEST-1"}
    search = await fixture.client.get(f"{assembly}/production/orders?search=TEST-2", headers=first_headers)
    assert search.json() == []
    response = await fixture.client.patch(f"{site}/engineers/{people[0]['id']}", json={
        "assembly_unit_ids": [units[1]["id"]],
    }, headers=manager_headers)
    assert response.status_code == 200, response.text
    denied = await fixture.client.get(f"{site}/my-workspace", headers=first_headers)
    assert denied.status_code == 401, denied.text
    new_headers = await login("engineer-one")
    denied = await fixture.client.post(f"{assembly}/orders/TEST-0/start-production", headers=new_headers)
    assert denied.status_code == 404, denied.text
    remaining = await fixture.client.get(f"{assembly}/production/orders", headers=new_headers)
    assert [row["order_number"] for row in remaining.json()] == ["TEST-1"]
    async with fixture.db() as db:
        orders = (await db.scalars(select(AssemblyOrderModel).order_by(AssemblyOrderModel.order_number))).all()
        assert [order.assigned_operator for order in orders] == ["engineer-one", "engineer-one", "engineer-two"]


@pytest.mark.parametrize("endpoint", ["catalog", "summary", "records", "detail", "export", "journeys"])
def test_head_admin_reporting_paths_are_read_only(endpoint):
    path = f"/api/v1/reports/{endpoint}"
    assert permits_head_admin_request(path, "GET")
    for method in ("POST", "PATCH", "PUT", "DELETE"):
        assert not permits_head_admin_request(path, method)
    assert not permits_head_admin_request("/api/v1/admin/audit-logs", "GET")
    assert not permits_head_admin_request("/api/v1/admin/assembly-units", "POST")
    assert not permits_head_admin_request("/api/v1/reports/activity", "GET")


@pytest.mark.asyncio
async def test_supplier_team_identity_scope_and_grants(fixture, monkeypatch):
    secret = "synthetic-delegation-password"
    settings = Settings(environment="test")
    monkeypatch.setattr(supplier_team, "get_settings", lambda: settings)
    async with fixture.db() as db:
        orgs = [SupplierModel(supplier_name=name, registered_company_name=name, vendor_type="MANUFACTURER",
                             industry="GENERAL", gstin=f"SYN-ORG-{index}", supplier_code=name.upper(), status="Active")
                for index, name in enumerate(("Alpha", "Beta"))]
        head = UserAccountModel(username="scope-head", employee_id="SCOPE-HEAD", email="head-scope@example.invalid",
                                full_name="Scope Head", role="HEAD_ADMIN", password_hash=hash_password(secret))
        system_id = uuid4()
        system = UserAccountModel(
            id=system_id, username="scope-system", employee_id="SCOPE-SYSTEM", email="system-scope@example.invalid",
            full_name="Scope System", role="SYSTEM_ADMIN", password_hash=hash_password(secret),
            system_admin_recovery_id=system_id,
        )
        db.add_all([head, system, *orgs])
        await db.commit()

    client = fixture.client
    primary_url = "/api/v1/admin/supplier-primary"
    team_url = "/api/v1/supplier-team"

    async def login(username):
        return await client.post("/api/v1/auth/login", json={"username": username, "password": secret})

    def headers(response):
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def identity(username):
        return {"username": username, "full_name": username, "email": f"{username}@example.invalid", "password": secret}

    head_headers = headers(await login(head.username))
    assert (await client.post(primary_url, headers=head_headers, json=identity("ambiguous"))).status_code == 409
    accounts = []
    for index, org in enumerate(orgs):
        settings.primary_supplier_code = org.supplier_code
        assert (await client.get(primary_url, headers=head_headers)).json()["can_create"]
        result = await client.post(primary_url, headers=head_headers, json=identity(f"primary-{index}"))
        assert result.status_code == 201, result.text
        accounts.append(result.json())
        assert result.json()["organization"] == org.supplier_name
        assert result.json()["status"] == "ACTIVE"
    settings.primary_supplier_code = "ALPHA"
    status = (await client.get(primary_url, headers=head_headers)).json()
    assert status["account"]["id"] == accounts[0]["id"]
    assert status["can_create"] is False
    duplicate = await client.post(primary_url, headers=head_headers, json=identity("extra-primary"))
    assert duplicate.status_code == 409
    primary_a = headers(await login("primary-0"))
    primary_b = headers(await login("primary-1"))
    assert (await client.post(team_url, headers=primary_a, json={
        **identity("overscoped"), "page_permissions": {"/reports": "WRITE"},
    })).status_code == 403
    for index in range(5):
        result = await client.post(team_url, headers=primary_a, json={
            **identity(f"member-{index}"), "page_permissions": {"/supplier-materials": "READ"},
        })
        assert result.status_code == 201, result.text
    team = (await client.get(team_url, headers=primary_a)).json()["accounts"]
    assert len(team) == 5
    assert (await client.get(team_url, headers=primary_b)).json()["accounts"] == []
    member = team[0]
    assert (await client.post(f"{team_url}/{member['id']}/lifecycle", headers=primary_b,
                              json={"action": "deactivate"})).status_code == 404
    session = await login(member["username"])
    assert session.json()["supplier_role"] == "SUPPLIER_USER"
    assert session.json()["page_permissions"] == {"/supplier-materials": "READ"}
    member_headers = headers(session)
    assert (await client.get(team_url, headers=member_headers)).status_code == 403
    assert (await client.get("/api/v1/admin/users", headers=member_headers)).status_code == 403
    users = (await client.get("/api/v1/admin/users", headers=head_headers)).json()
    assert any(row["id"] == member["id"] and row["created_by"] == "primary-0" and row["organization"] == "Alpha"
               and row["page_permissions"] == {"/supplier-materials": "READ"} for row in users)

    action_url = f"{team_url}/{member['id']}/lifecycle"
    assert (await client.post(action_url, headers=primary_a, json={"action": "revoke-sessions"})).status_code == 200
    assert (await client.get(f"{team_url}/profile", headers=member_headers)).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": session.json()["refresh_token"]})).status_code == 401
    assert (await client.post(action_url, headers=primary_a, json={"action": "deactivate"})).status_code == 200
    assert (await login(member["username"])).status_code == 401
    assert (await client.post(action_url, headers=primary_a, json={"action": "activate"})).status_code == 200
    assert (await login(member["username"])).status_code == 200
    assert (await client.patch(primary_url, headers=head_headers, json={
        "account_id": accounts[1]["id"], "action": "deactivate",
    })).status_code == 404
    for action in ("revoke-sessions", "deactivate", "activate"):
        result = await client.patch(primary_url, headers=head_headers, json={
            "account_id": accounts[0]["id"], "action": action,
        })
        assert result.status_code == 200, result.text
        if action == "revoke-sessions":
            assert (await client.get(f"{team_url}/profile", headers=primary_a)).status_code == 401
        if action == "deactivate":
            assert (await login("primary-0")).status_code == 401
    assert (await login("primary-0")).status_code == 200
    system_headers = headers(await login(system.username))
    account_id = accounts[0]["id"]
    edit = {"account_id": account_id, "action": "edit", "username": "renamed-primary",
            "full_name": "Updated Supplier Admin", "email": "renamed@example.invalid"}
    assert (await client.patch(primary_url, headers=primary_b, json=edit)).status_code == 403
    assert (await client.patch(primary_url, headers=head_headers, json={**edit, "role": "HEAD_ADMIN"})).status_code == 422
    assert (await client.patch(primary_url, headers=head_headers, json={**edit, "username": "PRIMARY-1"})).status_code == 409
    updated = await client.patch(primary_url, headers=head_headers, json=edit)
    assert updated.status_code == 200, updated.text
    assert updated.json()["role"] == "SUPPLIER_ADMIN"
    assert updated.json()["organization"] == "Alpha"
    assert updated.json()["created_by"] == head.username
    old_session = headers(await login("renamed-primary"))
    new_password = "synthetic-reset-password"
    reset = {"account_id": account_id, "action": "reset-password", "password": new_password}
    assert (await client.patch(primary_url, headers=system_headers, json=reset)).status_code == 200
    assert (await client.get(f"{team_url}/profile", headers=old_session)).status_code == 401
    assert (await login("renamed-primary")).status_code == 401

    async def login_after_reset():
        return await client.post("/api/v1/auth/login", json={"username": "renamed-primary", "password": new_password})

    active_session = headers(await login_after_reset())
    assert (await client.patch(primary_url, headers=system_headers, json={
        "account_id": account_id, "action": "deactivate",
    })).status_code == 200
    assert (await client.get(f"{team_url}/profile", headers=active_session)).status_code == 401
    assert (await login_after_reset()).status_code == 401
    assert (await client.post(primary_url, headers=head_headers, json=identity("replacement"))).status_code == 409
    assert (await client.patch(primary_url, headers=system_headers, json={
        "account_id": account_id, "action": "activate",
    })).status_code == 200
    final_session = headers(await login_after_reset())
    assert len((await client.get(team_url, headers=final_session)).json()["accounts"]) == 5
    async with fixture.db() as db:
        audit = (await db.execute(select(SystemAuditLogModel.action, SystemAuditLogModel.actor_username).where(
            SystemAuditLogModel.target_reference == account_id,
        ))).all()
    assert ("SUPPLIER_ADMIN_EDIT", head.username) in audit
    for action in ("RESET_PASSWORD", "DEACTIVATE", "ACTIVATE"):
        assert (f"SUPPLIER_ADMIN_{action}", system.username) in audit


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [True, False])
async def test_primary_supplier_defaults_and_login(fixture, monkeypatch, empty):
    settings = Settings(environment="test")
    monkeypatch.setattr(supplier_team, "get_settings", lambda: settings)
    secret = "synthetic-default-password"
    async with fixture.db() as db:
        # The fixture is a disposable in-memory database.
        await db.execute(delete(SupplierUserModel))
        if empty:
            await db.execute(delete(SupplierModel))
        else:
            org = await db.scalar(select(SupplierModel))
            org.status = "Active"
            original_id = org.id
        db.add(UserAccountModel(username="bootstrap-head", employee_id="BOOTSTRAP-HEAD",
                                email="bootstrap@example.invalid", full_name="Bootstrap Head",
                                role="HEAD_ADMIN", password_hash=hash_password(secret)))
        await db.commit()
    client = fixture.client
    login = "/api/v1/auth/login"
    primary = "/api/v1/admin/supplier-primary"
    session = await client.post(login, json={"username": "bootstrap-head", "password": secret})
    headers = {"Authorization": f"Bearer {session.json()['token']}"}
    assert (await client.get(primary, headers=headers)).json()["can_create"]
    async with fixture.db() as db:
        assert await db.scalar(select(func.count()).select_from(SupplierModel)) == (0 if empty else 1)
    payload = {"username": "default-primary", "full_name": "Default Admin", "email": "default@example.invalid", "password": secret}
    assert (await client.post(primary, headers=headers, json={**payload, "organization_id": str(uuid4())})).status_code == 422
    result = await client.post(primary, headers=headers, json=payload)
    assert result.status_code == 201, result.text
    assert result.json()["status"] == "ACTIVE"
    session = await client.post(login, json={"username": payload["username"], "password": secret})
    assert session.status_code == 200 and session.json()["supplier_role"] == "SUPPLIER_ADMIN"
    async with fixture.db() as db:
        org = (await db.scalars(select(SupplierModel))).one()
        if empty:
            assert org.supplier_name == org.supplier_code == "MTU"
        else:
            assert org.id == original_id


@pytest.mark.asyncio
async def test_head_admin_account_lifecycle_and_delegated_scope(fixture):
    password = "synthetic-password"
    async with fixture.db() as db:
        system_id = uuid4()
        system = UserAccountModel(
            id=system_id,
            username="system-lifecycle", employee_id="SYSTEM-LIFECYCLE", email="system@example.invalid",
            full_name="System Admin", role="SYSTEM_ADMIN", password_hash=hash_password(password),
            system_admin_recovery_id=system_id,
        )
        pending = UserAccountModel(
            username="pending-head", employee_id="PENDING-HEAD", email="pending@example.invalid",
            full_name="Pending Head", role="HEAD_ADMIN", status="INACTIVE", password_hash=hash_password(password),
        )
        db.add_all([system, pending])
        await db.commit()

    client = fixture.client
    provision = "/api/v1/system-admin/head-admins"

    async def login(username):
        return await client.post("/api/v1/auth/login", json={"username": username, "password": password})

    def bearer(response):
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    admin = bearer(await login(system.username))
    assert (await login(pending.username)).status_code == 401
    pending_path = f"{provision}/{pending.id}/lifecycle"
    assert (await client.post(pending_path, headers=admin, json={"action": "activate"})).status_code == 422
    assert (await client.post(pending_path, headers=admin, json={"action": "activate", "password": password})).status_code == 200
    assert (await login(pending.username)).status_code == 200

    created = await client.post(provision, headers=admin, json={
        "username": "new-head", "email": "new-head@example.invalid", "full_name": "New Head", "password": password,
    })
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "ACTIVE"
    head_id = created.json()["id"]
    edited = await client.patch(f"{provision}/{head_id}", headers=admin, json={
        "username": "new-head", "email": "updated-head@example.invalid", "full_name": "Updated Head",
    })
    assert edited.status_code == 200
    path = f"{provision}/{head_id}/lifecycle"
    session = await login("new-head")
    head = bearer(session)
    users = "/api/v1/admin/users"
    assert [row["id"] for row in (await client.get(users, headers=head)).json()] == [str(fixture.staff_id)]
    legacy_dispatch = UserAccountModel(
        username="legacy-dispatch", employee_id="LEGACY-DISPATCH", email="legacy-dispatch@example.invalid",
        full_name="Legacy Dispatch", role="DISPATCH", status="INACTIVE", password_hash=hash_password(password),
    )
    async with fixture.db() as db:
        db.add(legacy_dispatch)
        await db.commit()
    assert (await login(legacy_dispatch.username)).status_code == 401
    assert (await client.patch(f"{users}/{legacy_dispatch.id}", headers=head, json={"status": "ACTIVE"})).status_code == 422
    assert (await login(legacy_dispatch.username)).status_code == 401
    audit = await client.get("/api/v1/admin/audit-logs", headers=head)
    assert audit.status_code == 403
    catalog = await client.get("/api/v1/reports/catalog", headers=head)
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["journey_access"] is True
    assert {"stock", "receipts", "orders", "inspections", "finished_goods", "dispatches"} <= {
        report["key"] for report in catalog.json()["reports"]
    }
    assert all("request_id" not in report["columns"] for report in catalog.json()["reports"])
    assert (await client.get("/api/v1/reports/activity", headers=head)).status_code == 404
    assert (await client.patch(f"{users}/{head_id}", headers=head, json={"status": "INACTIVE"})).status_code == 403
    assert (await client.patch(f"{users}/{system.id}", headers=head, json={"status": "INACTIVE"})).status_code == 403
    assert (await client.patch(f"{users}/{fixture.staff_id}", headers=head, json={
        "page_permissions": {"/admin": "WRITE"},
    })).status_code == 403
    assert (await client.patch(f"{users}/{fixture.staff_id}", headers=head, json={"status": "INACTIVE"})).status_code == 200
    assert (await login("staff-test")).status_code == 401
    assert (await client.get("/api/v1/system-admin/workspace", headers=head)).status_code == 403
    operational_payload = {
        "username": "site-under-head", "full_name": "Site Manager",
        "email": "site-under-head@example.invalid", "password": password,
        "role": "SITE_MANAGER", "page_permissions": {"/assembly/quality": "WRITE"},
    }
    allowed = await client.get("/api/v1/admin/roles", headers=head)
    assert {role["value"] for role in allowed.json()} == {
        "WAREHOUSE_MANAGER", "GATE_SECURITY", "GRN", "SITE_MANAGER", "SAFETY_ENGINEER",
    }
    for role in ("SYSTEM_ADMIN", "ASSEMBLY_MANAGER", "QUALITY", "SITE_ENGINEER"):
        assert (await client.post(users, headers=head, json={**operational_payload, "role": role})).status_code == 403
    dispatch_payload = {**operational_payload, "username": "dispatch-under-head", "email": "dispatch-under-head@example.invalid", "role": "DISPATCH"}
    assert (await client.post(users, headers=head, json=dispatch_payload)).status_code == 403
    assert (await client.patch(f"{users}/{fixture.staff_id}", headers=head, json={"role": "DISPATCH"})).status_code == 422
    units = "/api/v1/admin/assembly-units"
    assert (await client.post(units, headers=head, json={"unit_name": "Denied unit"})).status_code == 403
    assert (await client.patch(f"{units}/{fixture.staff_id}", headers=head, json={"unit_name": "Denied unit"})).status_code == 403
    assert (await client.post(users, headers=head, json={**operational_payload, "assembly_unit_code": "UNIT-01"})).status_code == 403
    operator = await client.post(users, headers=head, json=operational_payload)
    assert operator.status_code == 201, operator.text
    assert operator.json()["status"] == "ACTIVE"
    assert (await login(operational_payload["username"])).json()["roles"] == ["ASSEMBLY_MANAGER"]
    assert (await client.patch(f"{users}/{operator.json()['id']}", headers=head, json={"role": "QUALITY"})).status_code == 422
    async with fixture.db() as db:
        account = await db.get(UserAccountModel, UUID(operator.json()["id"]))
        assert account.created_by_account_id == UUID(head_id)

    assert (await client.post(path, headers=admin, json={"action": "revoke-sessions"})).status_code == 200
    assert (await client.get(users, headers=head)).status_code == 401
    refresh = "/api/v1/auth/refresh"
    assert (await client.post(refresh, json={"refresh_token": session.json()["refresh_token"]})).status_code == 401
    session = await login("new-head")
    head = bearer(session)
    assert (await client.post(path, headers=admin, json={"action": "deactivate"})).status_code == 200
    assert (await client.get(users, headers=head)).status_code == 401
    assert (await login("new-head")).status_code == 401
    assert (await client.post(path, headers=admin, json={"action": "activate", "password": password})).status_code == 200
    assert (await client.get(users, headers=head)).status_code == 401
    assert (await login("new-head")).status_code == 200


@pytest.mark.asyncio
async def test_supplier_deactivation_revokes_access_even_after_reactivation(fixture):
    client = fixture.client
    credentials = {"username": "supplier-test", "password": "synthetic-password"}
    login = await client.post("/auth/supplier-login", json=credentials)
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    assert (await client.get("/identity", headers=headers)).json()["permissions"] == ["material:read", "material:write"]
    path = f"/api/v1/admin/users/{fixture.supplier_directory_id}"
    assert (await client.patch(path, headers=ADMIN_HEADERS, json={"status": "INACTIVE"})).status_code == 200
    assert (await client.get("/identity", headers=headers)).status_code == 401
    assert (await client.post("/auth/supplier-login", json=credentials)).status_code == 401
    assert (await client.patch(path, headers=ADMIN_HEADERS, json={"status": "ACTIVE"})).status_code == 200
    assert (await client.get("/identity", headers=headers)).status_code == 401
    assert (await client.post("/auth/supplier-login", json=credentials)).status_code == 200


@pytest.mark.asyncio
async def test_revoked_supplier_session_never_uses_legacy_mirror(fixture):
    client = fixture.client
    digest = sha256(b"synthetic-token").hexdigest()
    now = datetime.now(timezone.utc)
    async with fixture.db() as db:
        account = await db.get(SupplierUserModel, fixture.supplier_user_id)
        account.auth_token_hash = digest
        account.auth_token_expires_at = now + timedelta(hours=1)
        await db.commit()
        headers = {"Authorization": "Bearer supplier-db-token-synthetic-token"}
        assert (await client.get("/identity", headers=headers)).status_code == 200
        db.add(UserSessionModel(
            user_id=account.id, user_type="SUPPLIER", token_hash=digest, is_active=False,
            revoked_at=now, expires_at=now + timedelta(hours=1),
        ))
        await db.commit()
    assert (await client.get("/identity", headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_staff_permission_edit_revokes_access_and_refresh(fixture):
    client = fixture.client
    credentials = {"username": "staff-test", "password": "synthetic-password"}
    login = await client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    issued = login.json()
    headers = {"Authorization": f"Bearer {issued['token']}"}
    assert (await client.get("/identity", headers=headers)).status_code == 200
    assert (await client.patch(
        f"/api/v1/admin/users/{fixture.staff_id}", headers=ADMIN_HEADERS,
        json={"page_permissions": {"/grn": "READ"}},
    )).status_code == 200
    assert (await client.get("/identity", headers=headers)).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": issued["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/login", json=credentials)).json()["page_permissions"] == {"/grn": "READ"}
