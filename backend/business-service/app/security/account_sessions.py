"""Account and persisted session checks shared by staff and supplier authentication."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.persistence.models import SupplierModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel, UserSessionModel


async def resolve_persisted_session(
    session: AsyncSession, token_hash: str, account_type: str, now: datetime,
) -> UserSessionModel | None:
    row = await session.scalar(select(UserSessionModel).where(UserSessionModel.token_hash == token_hash))
    if row is None:
        return None
    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if row.user_type != account_type or not row.is_active or row.revoked_at is not None or expires_at <= now:
        # A known session must never fall back to a mirrored legacy token.
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    return row


async def revoke_account_sessions(session: AsyncSession, user_id: UUID, account_type: str) -> None:
    await session.execute(
        update(UserSessionModel)
        .where(
            UserSessionModel.user_id == user_id,
            UserSessionModel.user_type == account_type,
            UserSessionModel.revoked_at.is_(None),
        )
        .values(is_active=False, revoked_at=datetime.now(timezone.utc))
    )


async def require_eligible_supplier(session: AsyncSession, supplier_id: UUID) -> None:
    supplier_status = await session.scalar(select(SupplierModel.status).where(SupplierModel.id == supplier_id))
    # Older databases default newly registered suppliers to Pending. That status
    # has historically permitted existing credentials and quotation links.
    if supplier_status is None or supplier_status.strip().upper() not in {"ACTIVE", "PENDING"}:
        raise HTTPException(status_code=401, detail="Supplier account is inactive")


async def supplier_directory_account(
    session: AsyncSession, supplier_id: UUID, username: str,
) -> UserAccountModel | None:
    await require_eligible_supplier(session, supplier_id)
    account = await session.scalar(select(UserAccountModel).where(
        UserAccountModel.username == username,
        UserAccountModel.role == "SUPPLIER",
    ))
    if account is not None and account.status != "ACTIVE":
        raise HTTPException(status_code=401, detail="Supplier account is inactive")
    return account
