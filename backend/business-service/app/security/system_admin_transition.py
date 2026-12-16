"""Explicit, audited System Admin conversion and recovery through the deployment CLI."""

import argparse
import asyncio
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.persistence.models import SupplierUserModel
from app.config.settings import get_settings
from app.database.session import session_scope
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.security.account_sessions import revoke_account_sessions
from app.security.administrative_policy import LEGACY_PRIVILEGED_ROLES


async def transition_system_admin(
    session: AsyncSession, *, mode: str, target_id: UUID, recovery_id: UUID, authorization: str,
) -> None:
    if mode not in {"activate", "recover"} or target_id == recovery_id or not authorization.strip():
        raise ValueError("An explicit target, different recovery account and authorization reference are required")
    accounts = (await session.scalars(
        select(UserAccountModel).where(UserAccountModel.id.in_([target_id, recovery_id]))
        .order_by(UserAccountModel.id).with_for_update()
    )).all()
    by_id = {row.id: row for row in accounts}
    target, recovery = by_id.get(target_id), by_id.get(recovery_id)
    if (
        target is None or recovery is None or recovery.status != "ACTIVE"
        or recovery.role.strip().upper() not in LEGACY_PRIVILEGED_ROLES
    ):
        raise ValueError("Recovery requires a separate active legacy administrator")
    linked_supplier = await session.scalar(select(SupplierUserModel.id).where(
        func.lower(SupplierUserModel.username).in_([target.username.lower(), recovery.username.lower()])
    ).limit(1))
    if linked_supplier is not None:
        raise ValueError("A supplier-linked login is ineligible for System Admin transition")
    previous_role = target.role
    if mode == "activate":
        if target.status != "ACTIVE" or previous_role.strip().upper() not in LEGACY_PRIVILEGED_ROLES:
            raise ValueError("Only an active persisted legacy administrator is eligible")
        if await session.scalar(select(UserAccountModel.id).where(
            UserAccountModel.system_admin_recovery_id == target.id
        ).limit(1)):
            raise ValueError("The designated recovery administrator cannot be converted")
        target.role = "SYSTEM_ADMIN"
        target.system_admin_recovery_id = recovery.id
        action = "SYSTEM_ADMIN_ACTIVATED"
    else:
        if target.role != "SYSTEM_ADMIN" or target.system_admin_recovery_id != recovery.id:
            raise ValueError("The target is not assigned to this recovery administrator")
        activation = await session.scalar(select(SystemAuditLogModel).where(
            SystemAuditLogModel.action == "SYSTEM_ADMIN_ACTIVATED",
            SystemAuditLogModel.target_reference == str(target.id),
        ).order_by(SystemAuditLogModel.occurred_at.desc()).limit(1))
        old_role = (activation.details or {}).get("previous_role", "") if activation else ""
        if old_role.strip().upper() not in LEGACY_PRIVILEGED_ROLES:
            raise ValueError("The original administrator role could not be verified")
        target.role = old_role
        target.system_admin_recovery_id = None
        action = "SYSTEM_ADMIN_RECOVERED"
    target.auth_token_hash = None
    target.auth_token_expires_at = None
    await revoke_account_sessions(session, target.id, "STAFF")
    database_actor = await session.scalar(text("SELECT current_user"))
    session.add(SystemAuditLogModel(
        actor_username=f"database:{database_actor}", module="SYSTEM_ADMIN", action=action,
        request_path="cli/system-admin-transition", target_reference=str(target.id),
        status_code=200, result="SUCCESS",
        details={
            "authorization_reference": authorization.strip(),
            "recovery_account_id": str(recovery.id),
            "previous_role": previous_role,
            "new_role": target.role,
        },
    ))


async def run_command(args: argparse.Namespace) -> None:
    if make_url(get_settings().database_url).host != args.expected_host:
        raise ValueError("Configured database host does not match --expected-host")
    async with session_scope() as session:
        database_name = await session.scalar(text("SELECT current_database()"))
        if database_name != args.expected_database:
            raise ValueError("Connected database name does not match --expected-database")
        await transition_system_admin(
            session, mode=args.mode, target_id=args.account_id,
            recovery_id=args.recovery_account_id, authorization=args.authorization_ref,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("activate", "recover"))
    parser.add_argument("--account-id", type=UUID, required=True)
    parser.add_argument("--recovery-account-id", type=UUID, required=True)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--expected-host", required=True)
    parser.add_argument("--authorization-ref", required=True)
    args = parser.parse_args()
    try:
        asyncio.run(run_command(args))
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    print("The account transition and its audit record were committed.")


if __name__ == "__main__":
    main()
