"""Primary supplier provisioning and organization-scoped team management."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.common.persistence.models import SupplierModel, SupplierUserModel
from app.config.settings import get_settings
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.security.account_sessions import revoke_account_sessions
from app.security.administrative_policy import (
    AccountAction, AccountScope, SUPPLIER_PERMISSION_CEILING, may_administer_account,
)
from app.security.dependencies import CurrentUser, get_current_user
from app.security.passwords import hash_password
from app.security.supplier_scope import TEAM_API

router = APIRouter(prefix=TEAM_API, tags=["supplier-team"])
head_router = APIRouter(prefix="/api/v1/admin/supplier-primary", tags=["supplier-primary"])


class SupplierIdentity(BaseModel, extra="forbid"):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    full_name: str = Field(min_length=2, max_length=128, pattern=r"\S")
    email: str = Field(max_length=128, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class PrimaryCreate(SupplierIdentity):
    password: str = Field(min_length=12, max_length=128, pattern=r"\S")


class PrimaryUpdate(BaseModel, extra="forbid"):
    account_id: UUID
    action: Literal["activate", "deactivate", "revoke-sessions", "reset-password"]
    password: str | None = Field(default=None, min_length=12, max_length=128, pattern=r"\S")


class PrimaryEdit(SupplierIdentity):
    account_id: UUID
    action: Literal["edit"]


class TeamCreate(SupplierIdentity):
    password: str = Field(min_length=12, max_length=128, pattern=r"\S")
    page_permissions: dict[str, Literal["READ", "WRITE"]] = Field(min_length=1, max_length=6)


class TeamEdit(SupplierIdentity):
    password: str | None = Field(default=None, min_length=12, max_length=128, pattern=r"\S")
    page_permissions: dict[str, Literal["READ", "WRITE"]] = Field(min_length=1, max_length=6)


class TeamLifecycle(BaseModel, extra="forbid"):
    action: Literal["activate", "deactivate", "revoke-sessions"]


def require_head(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles != ["HEAD_ADMIN"] or not user.staff_account_id or not user.session_id:
        raise HTTPException(403, "Head Admin access required")
    return user


def require_primary_manager(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles not in (["HEAD_ADMIN"], ["SYSTEM_ADMIN"]) or not user.staff_account_id or not user.session_id:
        raise HTTPException(403, "Head Admin or System Admin access required")
    return user


def require_managed_supplier(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles != ["SUPPLIER"] or not user.staff_account_id or not user.session_id or user.raw_claims.get(
        "supplier_role"
    ) not in {"SUPPLIER_ADMIN", "SUPPLIER_USER"}:
        raise HTTPException(403, "Managed supplier access required")
    return user


async def primary_actor(db, user: CurrentUser, *, lock: bool = False):
    actor = await db.get(UserAccountModel, UUID(user.staff_account_id), with_for_update=lock)
    if actor is None or actor.status != "ACTIVE" or actor.role != "SUPPLIER_ADMIN" or not actor.supplier_organization_id:
        raise HTTPException(403, "Primary Supplier Admin access required")
    return actor


def scope(account: UserAccountModel) -> AccountScope:
    return AccountScope(
        str(account.id), account.role,
        str(account.supplier_organization_id) if account.supplier_organization_id else None,
        account.status == "ACTIVE",
    )


def ceiling(actor: UserAccountModel) -> dict[str, str]:
    grants = actor.page_permissions or {}
    return {
        page: "READ" if maximum == "READ" else grants[page]
        for page, maximum in SUPPLIER_PERMISSION_CEILING.items()
        if grants.get(page) in {"READ", "WRITE"}
    }


def serialize(account, organization, creator=None):
    return {
        "id": str(account.id), "username": account.username, "full_name": account.full_name,
        "email": account.email, "role": account.role, "status": account.status,
        "organization": organization, "created_by": creator, "page_permissions": account.page_permissions,
    }


async def ensure_identity_available(db, payload: SupplierIdentity, target_id: UUID | None = None):
    query = select(UserAccountModel.id).where(or_(
        func.lower(UserAccountModel.username) == payload.username.lower(),
        func.lower(UserAccountModel.email) == payload.email.lower(),
    ))
    if target_id is not None:
        query = query.where(UserAccountModel.id != target_id)
    legacy = select(SupplierUserModel.id).where(func.lower(SupplierUserModel.username) == payload.username.lower())
    if await db.scalar(query.limit(1)) or await db.scalar(legacy.limit(1)):
        raise HTTPException(409, "Username or email is already in use")


def new_account(payload, *, creator: UUID, organization_id: UUID, role: str, permissions: dict) -> UserAccountModel:
    return UserAccountModel(
        id=uuid4(), employee_id=f"EMP-{uuid4().hex[:12].upper()}", username=payload.username.lower(),
        full_name=payload.full_name.strip(), email=payload.email.lower(), password_hash=hash_password(payload.password),
        created_by_account_id=creator, supplier_organization_id=organization_id,
        role=role, status="ACTIVE", page_permissions=dict(permissions),
    )


async def revoke_access(db, account):
    account.auth_token_hash = None
    account.auth_token_expires_at = None
    await revoke_account_sessions(db, account.id, "STAFF")


async def record_change(uow, actor, account, action: str, *, created: bool = False):
    uow.session.add(SystemAuditLogModel(
        actor_username=actor.username, actor_employee_id=actor.employee_id, actor_roles=actor.role,
        module="SUPPLIER_TEAM", action=action,
        request_path=head_router.prefix if account.role == "SUPPLIER_ADMIN" else TEAM_API,
        target_reference=str(account.id),
        status_code=201 if created else 200, result="SUCCESS",
        details={"supplier_id": str(account.supplier_organization_id), "role": account.role, "status": account.status},
    ))
    try:
        await uow.commit()
    except IntegrityError as exc:
        await uow.rollback()
        raise HTTPException(409, "Username, email, or primary supplier assignment is already in use") from exc


async def designated_supplier(db, *, create: bool = False):
    settings = get_settings()
    code = settings.primary_supplier_code.strip().upper()
    rows = (await db.scalars(select(SupplierModel).limit(2))).all()
    if not rows and create and db.bind.dialect.name == "postgresql":
        # Serialize the empty-table check with other supplier inserts.
        await db.execute(text("LOCK TABLE supplier IN SHARE ROW EXCLUSIVE MODE"))
        rows = (await db.scalars(select(SupplierModel).limit(2))).all()
    if not rows:
        if not create:
            return None
        name = settings.primary_supplier_name.strip()
        if not name:
            raise HTTPException(409, "Configure PRIMARY_SUPPLIER_NAME before creating the default supplier")
        supplier = SupplierModel(
            id=uuid4(), supplier_name=name, registered_company_name=name, supplier_code=code or "MTU",
            vendor_type="SUPPLIER", industry="GENERAL", gstin="NOT-REGISTERED", status="Active",
        )
        db.add(supplier)
        return supplier
    if code:
        matches = (await db.scalars(select(SupplierModel).where(
            func.upper(SupplierModel.supplier_code) == code,
        ).limit(2))).all()
        if len(matches) != 1:
            raise HTTPException(409, "PRIMARY_SUPPLIER_CODE must match exactly one existing supplier")
        return matches[0]
    if len(rows) != 1:
        raise HTTPException(409, "Multiple suppliers exist. Configure PRIMARY_SUPPLIER_CODE to designate the supplier.")
    return rows[0]


async def existing_primary(db, supplier_id, *, lock: bool = False):
    query = select(UserAccountModel).where(
        UserAccountModel.supplier_organization_id == supplier_id, UserAccountModel.role == "SUPPLIER_ADMIN",
    )
    return await db.scalar(query.with_for_update() if lock else query)


async def legacy_primary(db, supplier_id):
    return await db.scalar(select(SupplierUserModel.username).where(SupplierUserModel.supplier_id == supplier_id))


@head_router.get("")
async def primary_status(_: CurrentUser = Depends(require_head), uow: UnitOfWork = Depends(get_uow)):
    supplier = await designated_supplier(uow.session)
    if supplier is None:
        return {"account": None, "can_create": True, "message": None}
    account = await existing_primary(uow.session, supplier.id)
    if account is not None:
        return {
            "account": serialize(account, supplier.supplier_name), "can_create": False,
            "can_activate": supplier.status.strip().upper() == "ACTIVE", "message": None,
        }
    legacy = await legacy_primary(uow.session, supplier.id)
    message = (f"{supplier.supplier_name} already has the legacy supplier login {legacy}." if legacy
               else None if supplier.status.strip().upper() == "ACTIVE"
               else f"{supplier.supplier_name} must be active before a Supplier Admin can be created.")
    return {"account": None, "can_create": message is None, "message": message}


@head_router.post("", status_code=201)
async def provision_primary(payload: PrimaryCreate, user: CurrentUser = Depends(require_head), uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    actor = await db.get(UserAccountModel, UUID(user.staff_account_id), with_for_update=True)
    if actor is None or actor.role != "HEAD_ADMIN" or actor.status != "ACTIVE":
        raise HTTPException(403, "Head Admin access required")
    await ensure_identity_available(db, payload)
    supplier = await designated_supplier(db, create=True)
    new_supplier = inspect(supplier).pending
    if not new_supplier:
        supplier = await db.get(SupplierModel, supplier.id, with_for_update=True, populate_existing=True)
    if supplier is None or supplier.status.strip().upper() != "ACTIVE":
        raise HTTPException(409, "The designated supplier must be active")
    permissions = SUPPLIER_PERMISSION_CEILING
    occupied = None if new_supplier else (
        await existing_primary(db, supplier.id) or await legacy_primary(db, supplier.id)
    )
    if not may_administer_account(
        AccountScope(str(actor.id), actor.role), AccountScope(None, "SUPPLIER_ADMIN", str(supplier.id)),
        AccountAction.CREATE, requested_permissions=permissions, approved_permissions=permissions,
        primary_supplier_admin_available=occupied is None,
    ):
        raise HTTPException(409, "The designated supplier already has a primary login. Manage the existing account.")
    if new_supplier:
        try:
            await db.flush()
        except IntegrityError as exc:
            await uow.rollback()
            raise HTTPException(409, "The default supplier could not be initialized. Reopen the dialog and try again.") from exc
    account = new_account(payload, creator=actor.id, organization_id=supplier.id,
                          role="SUPPLIER_ADMIN", permissions=permissions)
    db.add(account)
    await record_change(uow, actor, account, "SUPPLIER_ADMIN_CREATED", created=True)
    return serialize(account, supplier.supplier_name, actor.username)


@head_router.patch("")
async def manage_primary(
    payload: PrimaryUpdate | PrimaryEdit,
    user: CurrentUser = Depends(require_primary_manager),
    uow: UnitOfWork = Depends(get_uow),
):
    db = uow.session
    actor = await db.get(UserAccountModel, UUID(user.staff_account_id), with_for_update=True)
    if actor is None or [actor.role] != user.roles or actor.status != "ACTIVE":
        raise HTTPException(403, "Supplier Admin management is outside your scope")
    if actor.role == "HEAD_ADMIN":
        designated = await designated_supplier(db)
        supplier_id = designated.id if designated else None
    else:
        supplier_id = await db.scalar(select(UserAccountModel.supplier_organization_id).where(
            UserAccountModel.id == payload.account_id, UserAccountModel.role == "SUPPLIER_ADMIN",
        ))
    supplier = await db.get(SupplierModel, supplier_id, with_for_update=True, populate_existing=True) if supplier_id else None
    account = await existing_primary(db, supplier.id, lock=True) if supplier else None
    if account is None or account.id != payload.account_id:
        raise HTTPException(404, "The designated Supplier Admin account was not found")
    action = {
        "activate": AccountAction.UPDATE_STATUS, "deactivate": AccountAction.DEACTIVATE,
        "revoke-sessions": AccountAction.REVOKE_ACCESS, "reset-password": AccountAction.MANAGE,
        "edit": AccountAction.MANAGE,
    }[payload.action]
    if not may_administer_account(scope(actor), scope(account), action):
        raise HTTPException(403, "Supplier Admin management is outside your scope")
    if payload.action == "activate":
        if supplier.status.strip().upper() != "ACTIVE":
            raise HTTPException(409, "The supplier organization must be active")
        if await legacy_primary(db, supplier.id):
            raise HTTPException(409, "The supplier organization already has a legacy primary login")
    if isinstance(payload, PrimaryEdit):
        await ensure_identity_available(db, payload, target_id=account.id)
        account.full_name = payload.full_name.strip()
        account.username = payload.username.lower()
        account.email = payload.email.lower()
    elif payload.action == "reset-password":
        if payload.password is None:
            raise HTTPException(422, "A new password is required")
        account.password_hash = hash_password(payload.password)
        account.failed_login_attempts = 0
        account.locked_until = None
    elif payload.action in {"activate", "deactivate"}:
        account.status = "ACTIVE" if payload.action == "activate" else "INACTIVE"
    if payload.action != "edit":
        await revoke_access(db, account)
    creator = await db.get(UserAccountModel, account.created_by_account_id) if account.created_by_account_id else None
    await record_change(uow, actor, account, "SUPPLIER_ADMIN_" + payload.action.upper().replace("-", "_"))
    return serialize(account, supplier.supplier_name, creator.username if creator else None)


@router.get("/profile")
async def supplier_profile(user: CurrentUser = Depends(require_managed_supplier), uow: UnitOfWork = Depends(get_uow)):
    supplier = await uow.session.get(SupplierModel, UUID(user.raw_claims["supplier_id"]))
    if supplier is None:
        raise HTTPException(404, "Supplier organization not found")
    return {"id": str(supplier.id), "supplier_name": supplier.supplier_name, "supplier_code": supplier.supplier_code}


@router.get("")
async def team_directory(user: CurrentUser = Depends(require_managed_supplier), uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    actor = await primary_actor(db, user)
    supplier = await db.get(SupplierModel, actor.supplier_organization_id)
    creator = aliased(UserAccountModel)
    rows = (await db.execute(select(UserAccountModel, creator.username)
        .outerjoin(creator, creator.id == UserAccountModel.created_by_account_id)
        .where(UserAccountModel.supplier_organization_id == actor.supplier_organization_id,
               UserAccountModel.role == "SUPPLIER_USER")
        .order_by(UserAccountModel.full_name, UserAccountModel.username))).all()
    return {
        "organization": supplier.supplier_name, "permission_ceiling": ceiling(actor),
        "accounts": [serialize(account, supplier.supplier_name, username) for account, username in rows],
    }


@router.post("", status_code=201)
async def create_team_user(payload: TeamCreate, user: CurrentUser = Depends(require_managed_supplier), uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    actor = await primary_actor(db, user, lock=True)
    target = AccountScope(None, "SUPPLIER_USER", str(actor.supplier_organization_id))
    if not may_administer_account(scope(actor), target, AccountAction.CREATE,
                                 requested_permissions=payload.page_permissions, approved_permissions=ceiling(actor)):
        raise HTTPException(403, "Page permissions exceed your supplier access")
    await ensure_identity_available(db, payload)
    supplier = await db.get(SupplierModel, actor.supplier_organization_id)
    account = new_account(payload, creator=actor.id, organization_id=supplier.id,
                          role="SUPPLIER_USER", permissions=payload.page_permissions)
    db.add(account)
    await record_change(uow, actor, account, "SUPPLIER_USER_CREATED", created=True)
    return serialize(account, supplier.supplier_name, actor.username)


async def team_target(db, actor, account_id: UUID, action: AccountAction):
    account = await db.scalar(select(UserAccountModel).where(
        UserAccountModel.id == account_id, UserAccountModel.role == "SUPPLIER_USER",
        UserAccountModel.supplier_organization_id == actor.supplier_organization_id,
    ).with_for_update())
    if account is None or not may_administer_account(scope(actor), scope(account), action):
        raise HTTPException(404, "Team account not found")
    return account


@router.patch("/{account_id}")
async def edit_team_user(account_id: UUID, payload: TeamEdit, user: CurrentUser = Depends(require_managed_supplier),
                         uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    actor = await primary_actor(db, user, lock=True)
    account = await team_target(db, actor, account_id, AccountAction.MANAGE)
    if not may_administer_account(scope(actor), scope(account), AccountAction.GRANT_PERMISSIONS,
                                 requested_permissions=payload.page_permissions, approved_permissions=ceiling(actor)):
        raise HTTPException(403, "Page permissions exceed your supplier access")
    await ensure_identity_available(db, payload, account.id)
    account.username, account.full_name, account.email = payload.username.lower(), payload.full_name.strip(), payload.email.lower()
    account.page_permissions = payload.page_permissions
    if payload.password is not None:
        account.password_hash = hash_password(payload.password)
        account.failed_login_attempts = 0
        account.locked_until = None
    await revoke_access(db, account)
    await record_change(uow, actor, account, "SUPPLIER_USER_UPDATED")
    return {"status": account.status}


@router.post("/{account_id}/lifecycle")
async def team_lifecycle(account_id: UUID, payload: TeamLifecycle, user: CurrentUser = Depends(require_managed_supplier),
                         uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    actor = await primary_actor(db, user, lock=True)
    action = {"activate": AccountAction.UPDATE_STATUS, "deactivate": AccountAction.DEACTIVATE,
              "revoke-sessions": AccountAction.REVOKE_ACCESS}[payload.action]
    account = await team_target(db, actor, account_id, action)
    if payload.action != "revoke-sessions":
        account.status = "ACTIVE" if payload.action == "activate" else "INACTIVE"
    await revoke_access(db, account)
    await record_change(uow, actor, account, "SUPPLIER_USER_" + payload.action.upper().replace("-", "_"))
    return {"status": account.status}
