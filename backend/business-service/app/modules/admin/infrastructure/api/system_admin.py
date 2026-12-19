"""System administration endpoints, scoped to persisted System Admin sessions."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.common.persistence.models import SupplierModel, SupplierUserModel
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.assembly.infrastructure.persistence.models import AssemblyProjectModel, AssemblyUnitModel, SiteEngineerUnitAssignmentModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel, UserSessionModel
from app.security.administrative_policy import AccountAction, AccountScope, may_administer_account
from app.security.account_sessions import revoke_account_sessions
from app.security.dependencies import CurrentUser, get_current_user
from app.security.passwords import hash_password
from app.security.system_admin_scope import SYSTEM_ADMIN_API

router = APIRouter(prefix=SYSTEM_ADMIN_API, tags=["system-admin"])
SECURITY_MODULES = ("ADMIN", "AUTH", "SYSTEM_ADMIN", "SUPPLIER_TEAM")


def require_system_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles != ["SYSTEM_ADMIN"] or not user.staff_account_id or not user.session_id:
        raise HTTPException(status_code=403, detail="System Admin access required")
    return user


class HeadAdminProfile(BaseModel, extra="forbid", str_strip_whitespace=True):
    full_name: str = Field(min_length=2, max_length=128)
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: str = Field(max_length=128, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


HeadAdminPassword = Annotated[str, StringConstraints(strip_whitespace=False, min_length=12, max_length=128, pattern=r"\S")]


class HeadAdminCreate(HeadAdminProfile):
    password: HeadAdminPassword


class HeadAdminLifecycle(BaseModel, extra="forbid"):
    action: Literal["activate", "deactivate", "revoke-sessions"]
    password: HeadAdminPassword | None = None


async def require_unique_identity(db, username: str, email: str, exclude_id: UUID | None = None):
    query = select(UserAccountModel.id).where(
        or_(func.lower(UserAccountModel.username) == username, func.lower(UserAccountModel.email) == email)
    )
    if exclude_id is not None:
        query = query.where(UserAccountModel.id != exclude_id)
    existing = await db.scalar(query.limit(1))
    supplier = await db.scalar(select(SupplierUserModel.id).where(func.lower(SupplierUserModel.username) == username).limit(1))
    if existing is not None or supplier is not None:
        raise HTTPException(status_code=409, detail="Username or email is already in use")


def audit_change(request: Request, user: CurrentUser, *, action: str, target: UUID, details: dict):
    return SystemAuditLogModel(
        actor_username=user.username, actor_employee_id=user.subject, actor_roles="SYSTEM_ADMIN",
        module="SYSTEM_ADMIN", action=action, request_path=request.url.path,
        target_reference=str(target), status_code=201 if action == "HEAD_ADMIN_PROVISIONED" else 200,
        result="SUCCESS", request_id=getattr(request.state, "request_id", None), details=details,
    )


@router.get("/workspace")
async def workspace(
    response: Response, user: CurrentUser = Depends(require_system_admin), uow: UnitOfWork = Depends(get_uow),
):
    response.headers["Cache-Control"] = "no-store"
    db = uow.session
    staff = (await db.scalars(select(UserAccountModel).order_by(UserAccountModel.username))).all()
    suppliers = (await db.scalars(select(SupplierUserModel).options(
        selectinload(SupplierUserModel.supplier)
    ).order_by(SupplierUserModel.username))).all()
    suppliers_by_name = {row.username: row for row in suppliers}
    linked_names = {row.username for row in staff if row.role == "SUPPLIER" and row.username in suppliers_by_name}
    accounts_by_id = {row.id: row.username for row in staff}
    organization_ids = {row.supplier_organization_id for row in staff if row.supplier_organization_id}
    organizations = dict((await db.execute(select(SupplierModel.id, SupplierModel.supplier_name)
        .where(SupplierModel.id.in_(organization_ids)))).all()) if organization_ids else {}
    directory = []
    for account in staff:
        linked = suppliers_by_name.get(account.username) if account.username in linked_names else None
        assignments = []
        if account.role.strip().upper() == "SITE_ENGINEER":
            assignments = (await db.execute(
                select(AssemblyUnitModel.unit_code, AssemblyUnitModel.unit_name, AssemblyProjectModel.project_code, AssemblyProjectModel.name)
                .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.assembly_unit_id == AssemblyUnitModel.id)
                .outerjoin(AssemblyProjectModel, AssemblyProjectModel.id == AssemblyUnitModel.project_id)
                .where(SiteEngineerUnitAssignmentModel.site_engineer_account_id == account.id,
                    SiteEngineerUnitAssignmentModel.is_active.is_(True))
            )).all()
        directory.append({
            "id": account.id, "name": account.full_name, "username": account.username,
            "role": account.role, "organization": organizations.get(account.supplier_organization_id) or (
                linked.supplier.supplier_name if linked else None),
            "status": account.status,
            "email": account.email if account.role == "HEAD_ADMIN" else None,
            "created_by": accounts_by_id.get(account.created_by_account_id),
            "page_permissions": account.page_permissions or {},
            "assignments": [{"unit_code": row.unit_code, "unit_name": row.unit_name,
                "project_code": row.project_code, "project_name": row.name} for row in assignments],
            "created_at": account.created_at, "last_login": account.last_login,
        })
    for supplier in suppliers:
        if supplier.username not in linked_names:
            directory.append({
                "id": supplier.id, "name": supplier.supplier.supplier_name, "username": supplier.username,
                "role": "SUPPLIER", "organization": supplier.supplier.supplier_name,
                "status": supplier.supplier.status, "created_by": None, "created_at": None, "last_login": None,
            })
    now = datetime.now(timezone.utc)
    active_sessions = (await db.scalars(
        select(UserSessionModel).where(
            UserSessionModel.is_active.is_(True), UserSessionModel.revoked_at.is_(None),
            UserSessionModel.expires_at > now,
        ).order_by(UserSessionModel.last_activity_at.desc()).limit(100)
    )).all()
    supplier_names = {row.id: row.username for row in suppliers}
    events = (await db.scalars(
        select(SystemAuditLogModel).where(SystemAuditLogModel.module.in_(SECURITY_MODULES))
        .order_by(SystemAuditLogModel.occurred_at.desc()).limit(100)
    )).all()
    await db.execute(text("SELECT 1"))
    settings = get_settings()
    return {
        "directory": directory,
        "sessions": [{
            "id": row.id,
            "owner": (supplier_names if row.user_type == "SUPPLIER" else accounts_by_id).get(row.user_id),
            "account_id": row.user_id, "account_type": row.user_type,
            "device": row.device_name, "last_activity": row.last_activity_at, "expires_at": row.expires_at,
        } for row in active_sessions],
        "active_session_count": await db.scalar(select(func.count()).select_from(UserSessionModel).where(
            UserSessionModel.is_active.is_(True), UserSessionModel.revoked_at.is_(None),
            UserSessionModel.expires_at > now,
        )),
        "audit": [{
            "id": row.id, "actor": row.actor_username, "action": row.action, "target": row.target_reference,
            "outcome": row.result, "timestamp": row.occurred_at, "request_id": row.request_id,
            "details": {key: value for key, value in (row.details or {}).items() if key != "authorization_reference"},
        } for row in events],
        "health": {"database": "Reachable", "environment": settings.environment},
        "permissions": {
            "provision_head_admin": may_administer_account(
                AccountScope(user.staff_account_id, "SYSTEM_ADMIN"),
                AccountScope(None, "HEAD_ADMIN"), AccountAction.CREATE,
            ),
            "revoke_head_admin_sessions": may_administer_account(
                AccountScope(user.staff_account_id, "SYSTEM_ADMIN"),
                AccountScope("head-admin", "HEAD_ADMIN"), AccountAction.REVOKE_ACCESS,
            ),
        },
        "configuration": {
            "password_login": not getattr(settings, "disable_db_login", False),
            "staff_refresh": settings.staff_refresh_enabled,
            "google_sso": bool(settings.oidc_google_client_id and settings.oidc_google_client_secret.get_secret_value()),
            "microsoft_sso": bool(
                settings.oidc_microsoft_tenant_id and settings.oidc_microsoft_client_id
                and settings.oidc_microsoft_client_secret.get_secret_value()
            ),
        },
    }


@router.post("/head-admins", status_code=201)
async def provision_head_admin(
    payload: HeadAdminCreate, request: Request, user: CurrentUser = Depends(require_system_admin),
    uow: UnitOfWork = Depends(get_uow),
):
    actor = AccountScope(user.staff_account_id, "SYSTEM_ADMIN")
    if not may_administer_account(actor, AccountScope(None, "HEAD_ADMIN"), AccountAction.CREATE):
        raise HTTPException(status_code=403, detail="Head Admin provisioning is restricted")
    username, email = payload.username.lower(), payload.email.lower()
    db = uow.session
    await require_unique_identity(db, username, email)
    account = UserAccountModel(
        id=uuid4(), employee_id=f"EMP-{uuid4().hex[:12].upper()}", username=username,
        full_name=payload.full_name, email=email, password_hash=hash_password(payload.password),
        role="HEAD_ADMIN", status="ACTIVE", created_by_account_id=UUID(user.staff_account_id),
        page_permissions={},
    )
    db.add(account)
    db.add(audit_change(
        request, user, action="HEAD_ADMIN_PROVISIONED", target=account.id,
        details={"role": "HEAD_ADMIN", "status": "ACTIVE"},
    ))
    try:
        await uow.commit()
    except IntegrityError as exc:
        await uow.rollback()
        raise HTTPException(status_code=409, detail="Account could not be provisioned because of an identity conflict") from exc
    request.state.audit_written = True
    return {"id": account.id, "username": account.username, "role": account.role, "status": account.status}


async def managed_head_admin(db, user: CurrentUser, account_id: UUID, action: AccountAction):
    account = await db.get(UserAccountModel, account_id, with_for_update=True)
    if account is None or not may_administer_account(
        AccountScope(user.staff_account_id, "SYSTEM_ADMIN"), AccountScope(str(account.id), account.role), action,
    ):
        raise HTTPException(status_code=404, detail="Head Admin account unavailable in this scope")
    return account


async def revoke_head_admin_access(db, account):
    account.auth_token_hash = None
    account.auth_token_expires_at = None
    await revoke_account_sessions(db, account.id, "STAFF")


@router.patch("/head-admins/{account_id}")
async def edit_head_admin(
    account_id: UUID, payload: HeadAdminProfile, request: Request,
    user: CurrentUser = Depends(require_system_admin), uow: UnitOfWork = Depends(get_uow),
):
    db = uow.session
    account = await managed_head_admin(db, user, account_id, AccountAction.MANAGE)
    username, email = payload.username.lower(), payload.email.lower()
    await require_unique_identity(db, username, email, account.id)
    if username != account.username or email != account.email:
        await revoke_head_admin_access(db, account)
    account.username, account.email, account.full_name = username, email, payload.full_name
    db.add(audit_change(request, user, action="HEAD_ADMIN_UPDATED", target=account.id, details={}))
    try:
        await uow.commit()
    except IntegrityError as exc:
        await uow.rollback()
        raise HTTPException(status_code=409, detail="Username or email is already in use") from exc
    request.state.audit_written = True
    return {"id": account.id, "status": account.status}


@router.post("/head-admins/{account_id}/lifecycle")
async def change_head_admin_access(
    account_id: UUID, payload: HeadAdminLifecycle, request: Request,
    user: CurrentUser = Depends(require_system_admin), uow: UnitOfWork = Depends(get_uow),
):
    action = {
        "activate": AccountAction.UPDATE_STATUS,
        "deactivate": AccountAction.DEACTIVATE,
        "revoke-sessions": AccountAction.REVOKE_ACCESS,
    }[payload.action]
    db = uow.session
    account = await managed_head_admin(db, user, account_id, action)
    previous = account.status
    if payload.action == "activate":
        if previous == "ACTIVE":
            raise HTTPException(status_code=409, detail="Account is already active")
        if payload.password is None:
            raise HTTPException(status_code=422, detail="Set an initial password to activate the account")
        account.password_hash = hash_password(payload.password)
        account.failed_login_attempts = 0
        account.locked_until = None
        account.status = "ACTIVE"
    elif payload.action == "deactivate":
        account.status = "INACTIVE"
    await revoke_head_admin_access(db, account)
    event = {"activate": "HEAD_ADMIN_ACTIVATED", "deactivate": "HEAD_ADMIN_DEACTIVATED",
             "revoke-sessions": "HEAD_ADMIN_SESSIONS_REVOKED"}[payload.action]
    db.add(audit_change(request, user, action=event, target=account.id,
                        details={"previous_status": previous, "status": account.status}))
    await uow.commit()
    request.state.audit_written = True
    return {"id": account.id, "status": account.status}


@router.post("/sessions/{session_id}/revoke")
async def revoke_session(
    session_id: UUID, request: Request, user: CurrentUser = Depends(require_system_admin),
    uow: UnitOfWork = Depends(get_uow),
):
    db = uow.session
    row = await db.get(UserSessionModel, session_id, with_for_update=True)
    if row is None or row.user_type != "STAFF":
        raise HTTPException(status_code=404, detail="Session unavailable in this scope")
    target = await db.get(UserAccountModel, row.user_id)
    if target is None or not (
        str(target.id) == user.staff_account_id
        or may_administer_account(
            AccountScope(user.staff_account_id, "SYSTEM_ADMIN"),
            AccountScope(str(target.id), target.role), AccountAction.REVOKE_ACCESS,
        )
    ):
        raise HTTPException(status_code=404, detail="Session unavailable in this scope")
    row.is_active = False
    row.revoked_at = datetime.now(timezone.utc)
    if target.auth_token_hash and row.token_hash in target.auth_token_hash.split(","):
        target.auth_token_hash = ",".join(
            digest for digest in target.auth_token_hash.split(",") if digest != row.token_hash
        ) or None
    db.add(audit_change(request, user, action="SESSION_REVOKED", target=session_id, details={"account_id": str(target.id)}))
    await uow.commit()
    request.state.audit_written = True
    return {"revoked": True}
