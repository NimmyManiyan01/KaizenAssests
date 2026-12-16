import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.config.settings import Settings
from app.database import session as database
from app.database.session import UnitOfWork, get_uow
from app.middleware import audit_log
from app.middleware.request_context import RequestContextMiddleware
from app.modules.admin.infrastructure.api.router import router as admin_router
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.warehouse.infrastructure.persistence.models import (
    StaffRefreshTokenModel, UserAccountModel, UserSessionModel, WarehouseModel,
)
from app.security import dependencies, router as auth
from app.security.passwords import hash_password
from app.security.administrative_policy import (
    AccountAction as Action,
    AccountScope,
    AdministrativeRole as Role,
    may_administer_account as allowed,
)


SYSTEM = AccountScope("system", Role.SYSTEM_ADMIN)
HEAD = AccountScope("head", Role.HEAD_ADMIN)
SUPPLIER_ADMIN = AccountScope("supplier-admin", Role.SUPPLIER_ADMIN, "supplier-one")
SUPPLIER_USER = AccountScope("supplier-user", Role.SUPPLIER_USER, "supplier-one")
WAREHOUSE = AccountScope("warehouse", "WAREHOUSE_MANAGER")


@pytest.mark.parametrize(("actor", "target", "expected"), [
    (SYSTEM, HEAD, True),
    (SYSTEM, WAREHOUSE, False),
    (HEAD, SYSTEM, False),
    (HEAD, HEAD, False),
    (HEAD, WAREHOUSE, True),
    (HEAD, SUPPLIER_ADMIN, True),
    (HEAD, SUPPLIER_USER, False),
    (SUPPLIER_ADMIN, SUPPLIER_USER, True),
    (SUPPLIER_ADMIN, WAREHOUSE, False),
    (SUPPLIER_ADMIN, SUPPLIER_ADMIN, False),
    (SUPPLIER_ADMIN, replace(SUPPLIER_USER, supplier_id="supplier-two"), False),
    (SUPPLIER_USER, SUPPLIER_USER, False),
])
def test_provisioning_hierarchy(actor, target, expected):
    assert allowed(
        actor, replace(target, id=None), Action.CREATE, primary_supplier_admin_available=True,
    ) is expected


def test_primary_supplier_admin_requires_verified_availability():
    assert not allowed(HEAD, replace(SUPPLIER_ADMIN, id=None), Action.CREATE)


@pytest.mark.parametrize("action", [Action.MANAGE, Action.UPDATE_STATUS, Action.DEACTIVATE, Action.REVOKE_ACCESS])
def test_account_management_scope(action):
    assert allowed(HEAD, WAREHOUSE, action)
    assert allowed(SYSTEM, HEAD, action)
    assert allowed(SUPPLIER_ADMIN, SUPPLIER_USER, action)
    assert not allowed(HEAD, SYSTEM, action)
    assert not allowed(HEAD, SUPPLIER_USER, action)
    assert not allowed(SUPPLIER_ADMIN, replace(SUPPLIER_USER, supplier_id="supplier-two"), action)
    assert not allowed(SUPPLIER_USER, SUPPLIER_ADMIN, action)
    assert not allowed(HEAD, HEAD, action)
    assert not allowed(replace(HEAD, active=False), WAREHOUSE, action)


def test_directory_visibility():
    for account in (SYSTEM, HEAD, WAREHOUSE, SUPPLIER_ADMIN, SUPPLIER_USER):
        assert allowed(SYSTEM, account, Action.VIEW)
    assert allowed(HEAD, SUPPLIER_USER, Action.VIEW)
    assert not allowed(HEAD, SYSTEM, Action.VIEW)
    assert not allowed(SUPPLIER_ADMIN, replace(SUPPLIER_USER, supplier_id=None), Action.VIEW)
    assert not allowed(SUPPLIER_USER, SUPPLIER_ADMIN, Action.VIEW)


@pytest.mark.parametrize("role", [*Role, "ADMIN", "SUPER_ADMIN", "ADMIN_OFFICER", "WAREHOUSE_OPERATOR", "DISPATCH", "ASSEMBLY_MANAGER", "QUALITY"])
def test_head_admin_cannot_assign_unapproved_roles(role):
    assert not allowed(HEAD, WAREHOUSE, Action.ASSIGN_ROLE, new_role=role)
    assert allowed(HEAD, WAREHOUSE, Action.ASSIGN_ROLE, new_role="GRN")


@pytest.mark.parametrize("alias", ["ADMIN", "SUPER_ADMIN", "SUPERUSER", "ADMIN_OFFICER", "system admin"])
def test_legacy_roles_have_no_delegated_authority(alias):
    assert not allowed(replace(SYSTEM, role=alias), HEAD, Action.VIEW)
    assert not allowed(replace(SYSTEM, role=alias), replace(HEAD, id=None), Action.CREATE)


def test_permission_ceiling_and_scope():
    def grant(actor, target, page, level, ceiling):
        return allowed(
            actor, target, Action.GRANT_PERMISSIONS,
            requested_permissions={page: level}, approved_permissions=ceiling,
        )

    page = "/supplier-materials"
    assert grant(SUPPLIER_ADMIN, SUPPLIER_USER, page, "READ", {page: "WRITE"})
    assert grant(SUPPLIER_ADMIN, replace(SUPPLIER_USER, id=None), page, "READ", {page: "READ"})
    assert not grant(SUPPLIER_ADMIN, SUPPLIER_USER, page, "WRITE", {page: "READ"})
    assert not grant(SUPPLIER_ADMIN, SUPPLIER_USER, page, "READ", {})
    assert not grant(SUPPLIER_ADMIN, SUPPLIER_USER, "/inventory", "READ", {"/inventory": "READ"})
    assert not grant(HEAD, WAREHOUSE, "/admin/audit", "READ", {"/admin/audit": "READ"})
    assert not grant(HEAD, HEAD, "/reports", "READ", {"/reports": "READ"})
    assert not grant(SUPPLIER_USER, SUPPLIER_USER, page, "READ", {page: "READ"})
    assert grant(SYSTEM, replace(SYSTEM, id="system-peer"), "/admin/audit", "READ", {"/admin/audit": "READ"})
    proposed_user = replace(SUPPLIER_USER, id=None)
    assert allowed(
        SUPPLIER_ADMIN, proposed_user, Action.CREATE,
        requested_permissions={page: "READ"}, approved_permissions={page: "READ"},
    )
    assert not allowed(
        SUPPLIER_ADMIN, proposed_user, Action.CREATE,
        requested_permissions={page: "WRITE"}, approved_permissions={page: "READ"},
    )


@pytest.fixture
def api(monkeypatch):
    identity = dependencies.CurrentUser("actor", "actor", ["ADMIN"], [], {})
    resolver = AsyncMock(return_value=identity)
    monkeypatch.setattr(dependencies, "_resolve_current_user", resolver)
    session = AsyncMock()
    app = FastAPI()
    app.include_router(admin_router)
    app.dependency_overrides[get_uow] = lambda: SimpleNamespace(session=session)

    @app.get("/warehouse")
    async def warehouse(_=Depends(dependencies.require_permission("warehouse:write"))):
        return {"ok": True}

    return TestClient(app), resolver, session


@pytest.mark.parametrize("role", [*Role, "head-admin"])
def test_reserved_roles_cannot_enter_admin_or_operational_api(api, role):
    client, resolver, session = api
    resolver.return_value = replace(resolver.return_value, roles=["ADMIN", role], permissions=["warehouse:write"])
    assert client.get("/api/v1/admin/roles").status_code == 403
    assert client.get("/warehouse").status_code == 403
    session.execute.assert_not_awaited()


def test_existing_admin_and_warehouse_route_access(api):
    client, resolver, _ = api
    assert client.get("/api/v1/admin/roles").status_code == 200
    resolver.return_value = replace(resolver.return_value, roles=["WAREHOUSE_MANAGER"])
    assert client.get("/api/v1/admin/roles").status_code == 403
    assert client.get("/warehouse").status_code == 200


@pytest.mark.parametrize("role", [*Role, "ADMIN", "super admin", "ADMIN_OFFICER", "SUPERUSER"])
def test_generic_endpoints_reject_privileged_role_assignment(api, role):
    client, _, session = api
    response = client.post("/api/v1/admin/users", json={
        "username": "invented", "full_name": "Test Account", "email": "test@example.invalid",
        "password": "synthetic-password", "role": role, "supplier_id": "untrusted",
    })
    assert response.status_code == 422
    session.execute.assert_not_awaited()
    session.get.return_value = SimpleNamespace(role="GRN", id=uuid4(), employee_id="other", username="other")
    assert client.patch(f"/api/v1/admin/users/{uuid4()}", json={"role": role}).status_code == 422
    session.execute.assert_not_awaited()


def test_generic_update_cannot_modify_reserved_account_or_self_permissions(api):
    client, _, session = api
    session.get.return_value = SimpleNamespace(role=Role.SYSTEM_ADMIN)
    assert client.patch(f"/api/v1/admin/users/{uuid4()}", json={"status": "INACTIVE"}).status_code == 403
    session.get.return_value = SimpleNamespace(
        role="ADMIN", id=uuid4(), employee_id="actor", username="actor", page_permissions={},
    )
    response = client.patch(f"/api/v1/admin/users/{uuid4()}", json={"page_permissions": {"/admin/audit": "WRITE"}})
    assert response.status_code == 403
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("new_role", "new_status", "status_code"), [
    ("GRN", "INACTIVE", 401),
])
async def test_existing_operational_login_and_live_access_changes(monkeypatch, new_role, new_status, status_code):
    settings = Settings(environment="test", staff_refresh_enabled=True)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionFactory", factory)
    try:
        async with engine.begin() as connection:
            for model in (WarehouseModel, UserAccountModel, UserSessionModel, StaffRefreshTokenModel):
                await connection.run_sync(model.__table__.create)
        async with factory() as db:
            uow = UnitOfWork()
            uow.session = db
            password = "synthetic-password"
            account = UserAccountModel(
                username="rbac-grn", employee_id="RBAC-GRN", email="grn@example.invalid",
                full_name="GRN Test Account", role="GRN", password_hash=hash_password(password),
                warehouse=None,
            )
            db.add(account)
            await db.commit()
            request = Request({"type": "http", "headers": []})
            login = auth.DevLoginRequest(username=account.username, password=password)
            issued = await auth.dev_login(login, request, Response(), uow)
            credentials = dependencies.HTTPAuthorizationCredentials(scheme="Bearer", credentials=issued["token"])
            assert (await dependencies.get_current_user(request, credentials)).roles == ["GRN"]

            account.role = new_role
            account.status = new_status
            await db.commit()
            with pytest.raises(HTTPException) as denied:
                await dependencies.get_current_user(request, credentials)
            assert denied.value.status_code == status_code
            with pytest.raises(HTTPException) as refresh_denied:
                await auth.refresh_staff_session(
                    auth.StaffRefreshRequest(refresh_token=issued["refresh_token"]), Response(), uow,
                )
            assert refresh_denied.value.status_code == 401
            with pytest.raises(HTTPException) as login_denied:
                await auth.dev_login(login, request, Response(), uow)
            assert login_denied.value.status_code == status_code
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_rejected_privileged_creation_is_audited_without_credentials(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(audit_log, "AsyncSessionFactory", factory)
    monkeypatch.setattr(dependencies, "_resolve_current_user", AsyncMock(
        return_value=dependencies.CurrentUser("verified-id", "verified-admin", ["ADMIN"], [], {}),
    ))
    persisted = asyncio.Event()
    persist = audit_log._persist_audit_log_entry

    async def persist_and_signal(entry):
        await persist(entry)
        persisted.set()

    monkeypatch.setattr(audit_log, "_persist_audit_log_entry", persist_and_signal)
    app = FastAPI()
    app.include_router(admin_router)
    app.dependency_overrides[get_uow] = lambda: SimpleNamespace()
    app.add_middleware(audit_log.AuditLogMiddleware)
    app.add_middleware(RequestContextMiddleware)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(SystemAuditLogModel.__table__.create)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/admin/users",
                headers={"X-User-Name": "untrusted-header"},
                json={
                    "username": "invented", "full_name": "Test Account", "email": "test@example.invalid",
                    "password": "synthetic-password", "role": Role.HEAD_ADMIN,
                },
            )
        assert response.status_code == 422
        await asyncio.wait_for(persisted.wait(), timeout=2)
        async with factory() as db:
            entry = (await db.execute(select(SystemAuditLogModel))).scalar_one()
            assert entry.actor_username == "verified-admin"
            assert entry.action == "POST"
            assert entry.result == "FAILED"
            assert entry.status_code == 422
            assert entry.request_id
            assert "synthetic-password" not in str(vars(entry))
    finally:
        await engine.dispose()
