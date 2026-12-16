import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.config.settings import Settings
from app.database.session import UnitOfWork
from app.modules.warehouse.infrastructure.persistence.models import (
    StaffRefreshTokenModel, UserAccountModel, UserSessionModel, WarehouseModel,
)
from app.security import router


@pytest.mark.asyncio
async def test_staff_refresh_rotates_and_revokes_on_replay(monkeypatch):
    monkeypatch.setattr(router, "get_settings", lambda: Settings(staff_refresh_enabled=True))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            for model in (WarehouseModel, UserAccountModel, UserSessionModel, StaffRefreshTokenModel):
                await connection.run_sync(model.__table__.create)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            uow = UnitOfWork()
            uow.session = db
            account = UserAccountModel(
                id=uuid.uuid4(), username="refresh-test", employee_id="TEST-REFRESH",
                full_name="Refresh Test", email="refresh@example.invalid",
                password_hash="unused", role="ADMIN", warehouse=None,
            )
            db.add(account)
            await db.flush()
            now = datetime.now(timezone.utc)
            original = await router._issue_staff_session(account, Request({"type": "http", "headers": []}), uow, now)
            session = (await db.get(StaffRefreshTokenModel, router.hashlib.sha256(
                original["refresh_token"].encode(),
            ).hexdigest())).session_id
            session_row = await db.get(UserSessionModel, session)
            session_row.expires_at = now - timedelta(seconds=1)
            await db.commit()

            old_request = router.StaffRefreshRequest(refresh_token=original["refresh_token"])
            replacement = await router.refresh_staff_session(old_request, Response(), uow)
            assert replacement["refresh_token"] != original["refresh_token"]
            assert replacement["token"] != original["token"]
            assert account.auth_token_hash is None

            with pytest.raises(HTTPException) as replay:
                await router.refresh_staff_session(old_request, Response(), uow)
            assert replay.value.status_code == 401
            assert not session_row.is_active
            with pytest.raises(HTTPException) as revoked:
                await router.refresh_staff_session(
                    router.StaffRefreshRequest(refresh_token=replacement["refresh_token"]), Response(), uow,
                )
            assert revoked.value.status_code == 401
    finally:
        await engine.dispose()
