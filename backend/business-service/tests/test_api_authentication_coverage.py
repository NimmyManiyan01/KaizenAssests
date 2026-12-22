"""API-01 / RBAC-10: every /api route needs a verified, active session unless it is listed as public.

These tests drive the real application, with its database replaced by an in-memory
SQLite one. The lifespan is not run, so no external service is contacted.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.common.persistence.models import AsnModel, SupplierModel
from app.config.settings import Settings
from app.database import session as database
from app.database.base import Base
from app.main import create_app
from app.middleware import auth_enforcement
from app.modules.receiving.infrastructure.persistence.models import GrnModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel, UserSessionModel
from app.security import dependencies
from app.security.supplier_scope import MANAGED_SUPPLIER_TOKEN_PREFIX
from app.security.system_admin_scope import (
    HEAD_ADMIN_TOKEN_PREFIX, SAFETY_ENGINEER_TOKEN_PREFIX, SYSTEM_ADMIN_TOKEN_PREFIX,
)

FAKE_TOKEN = "made-up-token"
SQLITE_UNSUPPORTED_TABLES = {"rack_occupancy_event"}  # PostgreSQL-only constraint syntax


# The only /api routes that may answer without a signed-in user. Adding one here
# is a security decision: say why it has to be public.
PUBLIC_API_ROUTES = {
    # Sign-in and session renewal: the caller has no valid access token yet.
    "/api/v1/auth/login",
    "/api/v1/auth/dev-login",
    "/api/v1/auth/supplier-login",
    "/api/v1/auth/refresh",
    "/api/v1/auth/oidc/{provider}/start",
    "/api/v1/auth/oidc/{provider}/callback",
    # Checks the old password itself; used for a forced first change.
    "/api/v1/auth/change-password",
    # The emailed one-time link is the credential.
    "/api/v1/auth/magic-login",
    "/api/v1/auth/verify-magic-token",
    # Landing-page assistant, rate limited.
    "/api/v1/assistant/chat/anonymous",
}
# Unknown text, plus unknown secrets behind each prefix the resolver recognises.
FAKE_TOKENS = (
    FAKE_TOKEN, "db-session-made-up", "mock-jwt-db-user-made-up", "staff-db-token-made-up", "supplier-db-token-made-up",
    MANAGED_SUPPLIER_TOKEN_PREFIX + "made-up", SYSTEM_ADMIN_TOKEN_PREFIX + "made-up",
    HEAD_ADMIN_TOKEN_PREFIX + "made-up", SAFETY_ENGINEER_TOKEN_PREFIX + "made-up",
)
# Routes that had no signed-in user check of their own when API-01 was found.
FORMER_GAPS = (
    "/api/v1/procurement/global-search?q=Synthetic",
    "/api/gate/asns/next-number",
    "/api/damage-claims/return-reasons",
    "/api/storage/inventory/movement-reasons",
    "/api/storage/inventory/stock-statuses",
    "/api/storage/inventory/adjustment-reasons",
    "/api/storage/inventory/role-permissions",
)


@dataclass
class ApiFixture:
    app: FastAPI
    engine: AsyncEngine
    client: httpx.AsyncClient
    grn_id: UUID
    sessions: async_sessionmaker

    async def sign_in(self, *, role="GRN", status="ACTIVE", expires_in=30, revoked=False) -> dict[str, str]:
        """Persist a synthetic staff session and return its request headers."""
        name = f"staff-{uuid4().hex[:8]}"
        secret = f"synthetic-{uuid4().hex}"
        now = datetime.now(timezone.utc)
        account = UserAccountModel(
            id=uuid4(), username=name, employee_id=name.upper(), full_name="Test Staff",
            email=f"{name}@example.invalid", role=role, status=status, password_hash="unused",
        )
        async with self.sessions() as db:
            db.add(account)
            db.add(UserSessionModel(
                user_id=account.id, user_type="STAFF", token_hash=sha256(secret.encode()).hexdigest(),
                created_at=now, last_activity_at=now, expires_at=now + timedelta(minutes=expires_in),
                is_active=not revoked, revoked_at=now if revoked else None,
            ))
            await db.commit()
        return bearer(f"db-session-{secret}")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(params=["local", "production"])
async def api(request, monkeypatch):
    # Copied, not constructed: a developer .env may set local-only flags.
    settings = Settings().model_copy(update={"environment": request.param})
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_enforcement, "get_settings", lambda: settings)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    # Rebind the shared factory itself: some modules import it by name, so
    # replacing the module attribute would leave them on the configured database.
    database.AsyncSessionFactory.configure(bind=engine)
    try:
        async with engine.begin() as connection:
            tables = [t for t in Base.metadata.sorted_tables if t.name not in SQLITE_UNSUPPORTED_TABLES]
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with database.AsyncSessionFactory() as db:
            supplier = SupplierModel(
                id=uuid4(), supplier_name="Synthetic Supplier", registered_company_name="Synthetic Supplier Ltd",
                vendor_type="MANUFACTURER", industry="GENERAL", gstin="SYNTHETIC-GSTIN", status="Active",
            )
            grn = GrnModel(id=uuid4(), grn_number="GRN-SYNTHETIC-1", status="DRAFT")
            db.add_all([supplier, grn])
            await db.commit()
        app = create_app()
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            yield ApiFixture(app, engine, client, grn.id, database.AsyncSessionFactory)
    finally:
        database.AsyncSessionFactory.configure(bind=database.engine)
        await engine.dispose()


@pytest.mark.asyncio
async def test_made_up_token_cannot_read_grn_detail(api):
    response = await api.client.get(f"/api/receiving/grn/{api.grn_id}", headers=bearer(FAKE_TOKEN))
    assert response.status_code == 401, response.text


@pytest.mark.asyncio
async def test_made_up_token_cannot_use_global_search(api):
    response = await api.client.get(
        "/api/v1/procurement/global-search", params={"q": "Synthetic"}, headers=bearer(FAKE_TOKEN),
    )
    assert response.status_code == 401, response.text


def api_routes(app: FastAPI) -> list[tuple[str, str, str]]:
    """Every (method, path template, callable URL) under /api."""
    return [
        (method, route.path, re.sub(r"{[^}]+}", str(uuid4()), route.path))
        for route in app.routes if isinstance(route, APIRoute) and route.path.startswith("/api")
        for method in sorted(route.methods - {"HEAD", "OPTIONS"})
    ]


@pytest.mark.asyncio
async def test_no_api_route_accepts_a_made_up_token(api):
    routes = api_routes(api.app)
    assert len(routes) > 300  # guards against a loop that silently checks nothing
    accepted = []
    for method, template, url in routes:
        if template in PUBLIC_API_ROUTES:
            continue
        response = await api.client.request(method, url, headers=bearer(FAKE_TOKEN))
        if response.status_code not in (401, 403):
            accepted.append(f"{response.status_code} {method} {template}")
    assert not accepted, "Routes that let a made-up token through:\n" + "\n".join(accepted)


def test_public_api_routes_are_exactly_the_reviewed_list():
    public = {template for _, template, url in api_routes(create_app()) if auth_enforcement.is_public_route(url)}
    assert public == PUBLIC_API_ROUTES


@pytest.mark.asyncio
async def test_every_kind_of_made_up_token_is_rejected(api):
    for token in FAKE_TOKENS:
        for url in (f"/api/receiving/grn/{api.grn_id}", *FORMER_GAPS):
            response = await api.client.get(url, headers=bearer(token))
            assert response.status_code in (401, 403), f"{token} {url}: {response.status_code}"


@pytest.mark.asyncio
async def test_signed_in_user_still_gets_data(api):
    headers = await api.sign_in()
    detail = await api.client.get(f"/api/receiving/grn/{api.grn_id}", headers=headers)
    assert (detail.status_code, detail.json()["grnNumber"]) == (200, "GRN-SYNTHETIC-1")
    search = await api.client.get("/api/v1/procurement/global-search", params={"q": "Synthetic"}, headers=headers)
    assert "Synthetic Supplier" in [row["title"] for row in search.json()["results"]]
    for url in FORMER_GAPS:
        response = await api.client.get(url, headers=headers)
        assert response.status_code == 200, f"{url}: {response.text}"


@pytest.mark.asyncio
async def test_ended_sessions_and_disabled_accounts_are_rejected(api):
    for state in ({"expires_in": -5}, {"revoked": True}, {"status": "INACTIVE"}):
        headers = await api.sign_in(**state)
        response = await api.client.get(f"/api/receiving/grn/{api.grn_id}", headers=headers)
        assert response.status_code == 401, f"{state}: {response.text}"


@pytest.mark.asyncio
async def test_rejection_is_readable_by_the_browser_app(api):
    response = await api.client.get(
        "/api/storage/inventory/stock-statuses", headers={**bearer(FAKE_TOKEN), "Origin": "http://localhost:8080"},
    )
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "http://localhost:8080"


@pytest.mark.asyncio
async def test_public_routes_stay_reachable_without_a_token(api):
    login = await api.client.post("/api/v1/auth/login", json={"username": "nobody", "password": "wrong-password"})
    assert "bearer" not in login.text.lower()
    assert (await api.client.post("/api/v1/auth/login", json={})).status_code == 422
    assert (await api.client.get("/health/live")).status_code == 200
    # The webhook is authenticated by its signature, so it must reach the handler.
    webhook = await api.client.post("/webhooks/events", json={})
    assert (webhook.status_code, webhook.json()["detail"]) == (401, "Missing X-Webhook-Signature header")
