import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.common.persistence.models import SupplierModel, SupplierUserModel
from app.database import session as database
from app.database.session import UnitOfWork, get_uow
from app.main import create_app
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.security.passwords import hash_password
from app.security.system_admin_transition import transition_system_admin


@pytest.mark.asyncio
async def test_system_admin_lifecycle_on_disposable_postgres(monkeypatch):
    url = os.environ.get("WMS_SYSTEM_ADMIN_TEST_DATABASE_URL")
    if not url:
        pytest.skip("An explicitly designated disposable PostgreSQL database is required")
    parsed = make_url(url)
    assert (parsed.host, parsed.database) == ("127.0.0.1", "wms_system_admin_test")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT current_database()")) == "wms_system_admin_test"
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(database, "AsyncSessionFactory", factory)
        from app.middleware import audit_log
        monkeypatch.setattr(audit_log, "AsyncSessionFactory", factory)

        async def request_uow():
            async with factory() as db:
                uow = UnitOfWork()
                uow.session = db
                yield uow

        application = create_app()
        application.dependency_overrides[get_uow] = request_uow
        password = "synthetic-disposable-password"
        original_hash = hash_password(password)
        roles = ["ADMIN", "SUPER_ADMIN", "SUPERUSER", "WAREHOUSE_MANAGER", "GATE_SECURITY", "GRN", "ASSEMBLY_MANAGER"]
        accounts = {
            role: UserAccountModel(
                id=uuid4(), employee_id=f"P2-{role}", username=f"p2-{role.lower()}",
                full_name=f"Synthetic {role}", email=f"{role.lower()}@example.invalid",
                password_hash=original_hash, role=role, status="ACTIVE",
            )
            for role in roles
        }
        target, recovery = accounts["ADMIN"], accounts["SUPER_ADMIN"]
        async with factory() as db:
            db.add_all(accounts.values())
            db.add(SupplierUserModel(
                id=uuid4(), username="p2-supplier", password_hash=original_hash,
                supplier=SupplierModel(
                    id=uuid4(), supplier_name="Synthetic supplier", registered_company_name="P2 Test Ltd",
                    vendor_type="MANUFACTURER", industry="OTHER", gstin="P2-FAKE-GSTIN",
                    supplier_code="P2-SYNTH-SUPPLIER", status="Active",
                ),
            ))
            await db.commit()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://127.0.0.1",
        ) as client:
            async def login(username, endpoint="login"):
                return await client.post(f"/api/v1/auth/{endpoint}", json={"username": username, "password": password})

            def auth(result):
                assert result.status_code == 200, result.text
                return {"Authorization": f"Bearer {result.json()['token']}"}

            old_session = await login(target.username)
            old_headers = auth(old_session)
            legacy_headers = auth(await login(recovery.username))
            peer_headers = auth(await login(accounts["SUPERUSER"].username))
            workspace = "/api/v1/system-admin/workspace"
            provision = "/api/v1/system-admin/head-admins"
            head_password = "synthetic-head-password"
            payload = {"full_name": "Synthetic Head Admin", "username": "p2-head",
                       "email": "p2-head@example.invalid", "password": head_password}
            assert (await client.get(workspace, headers=legacy_headers)).status_code == 403
            assert (await client.post(provision, headers=legacy_headers, json=payload)).status_code == 403
            assert (await client.post(provision, json=payload)).status_code == 401

            async with factory() as db:
                with pytest.raises(ValueError, match="different recovery"):
                    await transition_system_admin(
                        db, mode="activate", target_id=target.id, recovery_id=target.id, authorization="P2-SYNTH",
                    )
                await transition_system_admin(
                    db, mode="activate", target_id=target.id, recovery_id=recovery.id, authorization="P2-SYNTH",
                )
                await db.commit()
                converted = await db.get(UserAccountModel, target.id)
                assert converted.password_hash == original_hash
                assert converted.role == "SYSTEM_ADMIN"

            assert (await client.get("/api/v1/admin/roles", headers=old_headers)).status_code == 401
            if old_session.json().get("refresh_token"):
                assert (await client.post("/api/v1/auth/refresh", json={
                    "refresh_token": old_session.json()["refresh_token"],
                })).status_code == 401
            new_session = await login(target.username)
            sys_headers = auth(new_session)
            assert new_session.json()["roles"] == ["SYSTEM_ADMIN"]
            if new_session.json().get("refresh_token"):
                rotated = await client.post("/api/v1/auth/refresh", json={
                    "refresh_token": new_session.json()["refresh_token"],
                })
                assert (await client.get(workspace, headers=sys_headers)).status_code == 401
                sys_headers = auth(rotated)
            for method, path in (
                ("POST", "/api/receiving/grn"), ("POST", "/api/v1/admin/users"),
                ("GET", "/api/v1/reports/catalog"), ("GET", "/api/receiving/grn/x/documents/y/content"),
                ("POST", "/api/gate-entries"), ("PATCH", "/api/v1/inventory/adjustments"),
                ("POST", "/api/v1/assembly/orders"), ("POST", "/api/v1/dispatch/orders"),
            ):
                assert (await client.request(method, path, headers=sys_headers)).status_code == 403
            assert (await client.patch(f"/api/v1/admin/users/{recovery.id}", headers=peer_headers,
                json={"status": "INACTIVE"})).status_code == 409
            initial = await client.get(workspace, headers=sys_headers)
            assert initial.status_code == 200, initial.text
            assert {row["username"] for row in initial.json()["directory"]} >= {target.username, "p2-supplier"}
            assert original_hash not in initial.text
            assert (await client.post(provision, headers=sys_headers,
                json={**payload, "role": "SYSTEM_ADMIN"})).status_code == 422
            created = await client.post(provision, headers=sys_headers, json=payload)
            assert created.status_code == 201, created.text
            assert created.json()["status"] == "ACTIVE"
            assert (await client.post(provision, headers=sys_headers, json=payload)).status_code == 409
            head_login = await client.post("/api/v1/auth/login", json={
                "username": payload["username"], "password": head_password,
            })
            head_headers = auth(head_login)
            assert (await client.get(workspace, headers=head_headers)).status_code == 403
            assert (await client.get("/api/v1/admin/roles", headers=head_headers)).status_code == 200
            summary = (await client.get(workspace, headers=sys_headers)).json()
            assert any(row["created_by"] == target.username for row in summary["directory"] if row["username"] == "p2-head")
            assert {"HEAD_ADMIN_PROVISIONED", "HEAD_ADMIN_PROVISION_DENIED"} <= {row["action"] for row in summary["audit"]}
            additional_headers = auth(await login(target.username))
            additional_sessions = (await client.get(workspace, headers=additional_headers)).json()["sessions"]
            own_sessions = [row for row in additional_sessions if row["owner"] == target.username]
            assert len(own_sessions) == 2
            assert (await client.post(
                f"/api/v1/system-admin/sessions/{own_sessions[0]['id']}/revoke", headers=sys_headers,
            )).status_code == 200
            assert (await client.get(workspace, headers=additional_headers)).status_code == 401

            for role in roles[3:]:
                staff = await login(accounts[role].username)
                assert staff.json()["roles"] == [role]
                assert (await client.post(provision, headers=auth(staff), json=payload)).status_code == 403
            supplier = await login("p2-supplier", "supplier-login")
            assert (await client.post(provision, headers=auth(supplier), json=payload)).status_code == 403
            async with factory() as db:
                await transition_system_admin(
                    db, mode="recover", target_id=target.id, recovery_id=recovery.id, authorization="P2-RECOVERY",
                )
                await db.commit()
                restored = await db.get(UserAccountModel, target.id)
                assert restored.role == "ADMIN" and restored.password_hash == original_hash
                assert await db.scalar(select(SystemAuditLogModel.id).where(
                    SystemAuditLogModel.action == "SYSTEM_ADMIN_RECOVERED",
                    SystemAuditLogModel.target_reference == str(target.id),
                ))
            assert (await client.get(workspace, headers=sys_headers)).status_code == 401
            assert (await login(target.username)).json()["roles"] == ["ADMIN"]
    finally:
        await engine.dispose()
