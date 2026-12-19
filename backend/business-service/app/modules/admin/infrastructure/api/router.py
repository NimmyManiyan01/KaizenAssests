from __future__ import annotations
from decimal import Decimal

import logging
import re
import uuid
from datetime import date, datetime, timezone

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.common.persistence.models import AsnModel, MaterialModel, SupplierAddressModel, SupplierContactModel, SupplierModel, SupplierUserModel
from app.database.session import UnitOfWork, get_uow
from app.modules.assembly.infrastructure.persistence.models import AssemblyFinishedGoodsModel, AssemblyOrderModel, AssemblyProjectModel, AssemblyQualityInspectionModel, AssemblyUnitModel, SiteEngineerUnitAssignmentModel
from app.modules.dispatch.infrastructure.persistence.models import DispatchModel
from app.modules.dock.infrastructure.persistence.models import DockMasterModel
from app.modules.gate.infrastructure.persistence.models import GateEntryModel
from app.modules.receiving.infrastructure.persistence.models import GrnModel
from app.modules.storage.infrastructure.persistence.models import InventoryLocationBalanceModel, PutawayTaskModel
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel, WarehouseModel
from app.security.administrative_policy import (
    HEAD_ADMIN_ASSIGNABLE_ROLES, HEAD_ADMIN_MANAGED_STAFF_ROLES, LEGACY_PRIVILEGED_ROLES,
    OPERATIONAL_ROLES, SUPPLIER_ROLES, is_reserved_administrative_role,
)
from app.security.account_sessions import revoke_account_sessions
from app.security.dependencies import CurrentUser, get_current_user
from app.security.passwords import hash_password
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

ADMIN_ROLES = {"ADMIN", "HEAD_ADMIN", "SUPERUSER", "SUPER_ADMIN"}
MANAGED_ROLES = [
    {"value": "ADMIN", "label": "System Administrator"},
    {"value": "SUPPLIER", "label": "Supplier"},
    {"value": "WAREHOUSE_MANAGER", "label": "Warehouse Manager"},
    {"value": "GATE_SECURITY", "label": "Gate Security"},
    {"value": "GRN", "label": "GRN / Receiving"},
    {"value": "SITE_MANAGER", "label": "Site Manager"},
    {"value": "SAFETY_ENGINEER", "label": "Safety Engineer"},
]
ASSIGNABLE_ROLES = {item["value"] for item in MANAGED_ROLES} - LEGACY_PRIVILEGED_ROLES
HEAD_ADMIN_ROLES = [item for item in MANAGED_ROLES if item["value"] in HEAD_ADMIN_ASSIGNABLE_ROLES]


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    roles = {role.strip().upper() for role in user.roles}
    if not roles.intersection(ADMIN_ROLES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    if "HEAD_ADMIN" in roles and (user.roles != ["HEAD_ADMIN"] or not user.staff_account_id or not user.session_id):
        raise HTTPException(status_code=403, detail="A persisted Head Admin session is required")
    return user


def require_legacy_unit_admin(user: CurrentUser = Depends(require_admin)) -> CurrentUser:
    raise HTTPException(status_code=403, detail="Projects and assembly units are managed through the Site Manager workspace")


def require_site_manager(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles != ["ASSEMBLY_MANAGER"] or user.raw_claims.get("account_role") != "SITE_MANAGER" or not user.staff_account_id:
        raise HTTPException(status_code=403, detail="Site Manager access required")
    return user


def require_admin_or_site_manager(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles == ["ASSEMBLY_MANAGER"] and user.raw_claims.get("account_role") == "SITE_MANAGER" and user.staff_account_id:
        return user
    return require_admin(user)


def _site_project_dict(project: AssemblyProjectModel) -> dict:
    return {
        "id": str(project.id), "code": project.project_code, "name": project.name,
        "description": project.description, "customer_name": project.customer_name,
        "start_date": project.start_date.isoformat() if project.start_date else None,
        "expected_completion_date": project.expected_completion_date.isoformat() if project.expected_completion_date else None,
        "status": project.status, "created_at": project.created_at.isoformat(),
    }


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    full_name: str = Field(min_length=2, max_length=128)
    email: str = Field(min_length=3, max_length=128)
    password: str = Field(min_length=8, max_length=128)
    role: str
    shift_name: str | None = Field(default=None, max_length=64)
    assembly_unit_code: str | None = Field(default=None, max_length=64)
    page_permissions: dict[str, str] = Field(default_factory=dict)

    @field_validator("page_permissions")
    @classmethod
    def validate_page_permissions(cls, value: dict[str, str]) -> dict[str, str]:
        normalized = {str(key): str(access).upper() for key, access in value.items()}
        if any(access not in {"READ", "WRITE"} for access in normalized.values()):
            raise ValueError("Page access must be READ or WRITE")
        return normalized


class UserUpdate(BaseModel):
    username: str | None = Field(default=None, min_length=3, max_length=64)
    full_name: str | None = Field(default=None, min_length=2, max_length=128)
    email: str | None = Field(default=None, min_length=3, max_length=128)
    role: str | None = None
    shift_name: str | None = Field(default=None, max_length=64)
    assembly_unit_code: str | None = Field(default=None, max_length=64)
    status: str | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    page_permissions: dict[str, str] | None = None


class AssemblyUnitCreate(BaseModel):
    unit_name: str = Field(min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=255)


class AssemblyUnitUpdate(BaseModel):
    unit_name: str | None = Field(default=None, min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=255)
    status: str | None = None


class ProjectCreate(BaseModel, extra="forbid"):
    name: str = Field(min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    customer_name: str | None = Field(default=None, max_length=160)
    start_date: date | None = None
    expected_completion_date: date | None = None
    status: str = "PLANNED"


class ProjectUpdate(BaseModel, extra="forbid"):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    customer_name: str | None = Field(default=None, max_length=160)
    start_date: date | None = None
    expected_completion_date: date | None = None
    status: str | None = None


class SiteUnitCreate(BaseModel, extra="forbid"):
    unit_name: str = Field(min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=255)


class SiteUnitUpdate(BaseModel, extra="forbid"):
    unit_name: str | None = Field(default=None, min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=255)
    status: str | None = None
    project_id: uuid.UUID | None = None


class SiteEngineerCreate(BaseModel, extra="forbid"):
    username: str = Field(min_length=3, max_length=64)
    full_name: str = Field(min_length=2, max_length=128)
    email: str = Field(min_length=3, max_length=128)
    password: str = Field(min_length=8, max_length=128)
    assembly_unit_ids: list[uuid.UUID] = Field(min_length=1)


class SiteEngineerUpdate(BaseModel, extra="forbid"):
    full_name: str | None = Field(default=None, min_length=2, max_length=128)
    email: str | None = Field(default=None, min_length=3, max_length=128)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    status: str | None = None
    assembly_unit_ids: list[uuid.UUID] | None = None
    username: str | None = Field(default=None, min_length=3, max_length=64)


def serialize_user(account: UserAccountModel) -> dict:
    last_login_val = account.last_login
    if isinstance(last_login_val, datetime):
        aware = last_login_val.replace(tzinfo=timezone.utc) if last_login_val.tzinfo is None else last_login_val
        last_login_val = aware.isoformat()
    elif last_login_val is not None:
        last_login_val = str(last_login_val)

    created_at_val = account.created_at
    if isinstance(created_at_val, datetime):
        aware = created_at_val.replace(tzinfo=timezone.utc) if created_at_val.tzinfo is None else created_at_val
        created_at_val = aware.isoformat()
    elif created_at_val is not None:
        created_at_val = str(created_at_val)

    return {
        "id": str(account.id),
        "employee_id": account.employee_id,
        "username": account.username,
        "full_name": account.full_name,
        "email": account.email,
        "role": account.role.strip().upper().replace(" ", "_"),
        "shift_name": account.shift_name,
        "assembly_unit_code": account.assembly_unit_code,
        "status": account.status,
        "page_permissions": account.page_permissions or {},
        "last_login": last_login_val,
        "created_at": created_at_val,
    }


def is_current_account(account: UserAccountModel, user: CurrentUser) -> bool:
    """Match every identity shape emitted by the supported auth providers."""
    stable_candidates = {
        user.subject.strip().lower(),
        str(user.raw_claims.get("employee_id", "")).strip().lower(),
    }
    account_ids = {str(account.id).lower(), account.employee_id.lower()}
    if (stable_candidates - {""}).intersection(account_ids):
        return True

    # When the provider supplied an employee ID, it is authoritative. Falling
    # back to username here can mistake an operational account named "admin"
    # for the configured development administrator.
    if str(user.raw_claims.get("employee_id", "")).strip():
        return False
    return user.username.strip().lower() == account.username.lower()


def generate_employee_id() -> str:
    """Generate a compact, database-safe employee identifier."""
    return f"EMP-{uuid.uuid4().hex[:12].upper()}"


@router.get("/overview")
async def overview(
    user: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    async def count(model, *conditions) -> int:
        result = await uow.session.execute(select(func.count()).select_from(model).where(*conditions))
        return int(result.scalar_one())

    account_query = select(UserAccountModel).order_by(UserAccountModel.role, UserAccountModel.full_name)
    if user.roles == ["HEAD_ADMIN"]:
        account_query = account_query.where(UserAccountModel.role.in_(OPERATIONAL_ROLES))
    accounts = (await uow.session.execute(account_query)).scalars().all()
    total_users = len(accounts)
    active_users = sum(account.status == "ACTIVE" for account in accounts)
    operation_totals = {
        "gate_entries": await count(GateEntryModel),
        "grns": await count(GrnModel),
        "assembly_orders": await count(AssemblyOrderModel),
        "warehouses": await count(WarehouseModel),
        "active_warehouses": await count(WarehouseModel, func.upper(WarehouseModel.status) == "ACTIVE"),
    }
    if user.roles == ["HEAD_ADMIN"]:
        operation_totals.update({
            "materials": await count(MaterialModel),
            "asns": await count(AsnModel),
            "docks": await count(DockMasterModel, DockMasterModel.is_active.is_(True)),
            "quality_inspections": await count(AssemblyQualityInspectionModel),
            "inventory_balances": await count(InventoryLocationBalanceModel),
            "putaway_tasks": await count(PutawayTaskModel),
            "assembly_units": await count(AssemblyUnitModel),
            "finished_goods": await count(AssemblyFinishedGoodsModel),
            "dispatch_orders": await count(DispatchModel),
        })

    module_definitions = {
        "WAREHOUSE_MANAGER": ("Warehouse", "/inventory?tab=dashboard", "Inventory and warehouse operations"),
        "GATE_SECURITY": ("Gate", "/gate-dashboard", "Vehicle entry, verification and exit"),
        "GRN": ("GRN / Receiving", "/grn?tab=dashboard", "Goods receipt and receiving reports"),
        "ASSEMBLY_MANAGER": ("Assembly", "/assembly-dashboard", "Production, quality and finished goods"),
        "QUALITY": ("Quality", "/assembly/quality", "Incoming and finished-goods quality"),
        "SUPPLIER": ("Suppliers", "/supplier-dashboard", "ASN and finished-goods dispatches"),
    }
    grouped_modules: dict[str, dict] = {}
    assembly_units = (await uow.session.execute(
        select(AssemblyUnitModel).order_by(AssemblyUnitModel.unit_code)
    )).scalars().all()
    if assembly_units:
        grouped_modules["Assembly"] = {
            "key": "ASSEMBLY_MANAGER",
            "name": "Assembly",
            "route": "/assembly-dashboard",
            "description": "Independent production units, quality and finished goods",
            "users": [],
            "assembly_units": [
                {
                    "code": unit.unit_code,
                    "name": unit.unit_name,
                    "route": f"/assembly-dashboard?assembly_unit={unit.unit_code}",
                    "status": unit.status,
                    "users": [],
                }
                for unit in assembly_units
            ],
        }
    for account in accounts:
        role = account.role.strip().upper().replace(" ", "_")
        if role in {"DISPATCH", "DISPATCH_MANAGER"}:
            continue
        if role == "ASSEMBLY_MANAGER" and not (account.assembly_unit_code or "").strip():
            continue
        title, route, description = module_definitions.get(
            role, (role.replace("_", " ").title(), "/admin/users", "Module users and access")
        )
        module = grouped_modules.setdefault(title, {
            "key": role,
            "name": title,
            "route": route,
            "description": description,
            "users": [],
            "assembly_units": [],
        })
        identities = [account.username.lower(), account.employee_id.lower()]
        work_items = 0
        if role == "ASSEMBLY_MANAGER":
            work_items = await count(
                AssemblyOrderModel,
                or_(
                    func.lower(AssemblyOrderModel.created_by).in_(identities),
                    func.lower(AssemblyOrderModel.assigned_operator).in_(identities),
                ),
            )
        elif role == "GATE_SECURITY":
            work_items = await count(
                GateEntryModel,
                or_(
                    func.lower(GateEntryModel.security_officer_id).in_(identities),
                    func.lower(GateEntryModel.verified_by_user_id).in_(identities),
                ),
            )
        elif role == "GRN":
            work_items = await count(
                GrnModel,
                or_(
                    func.lower(GrnModel.received_by).in_(identities),
                    func.lower(GrnModel.posted_by).in_(identities),
                ),
            )
        user_data = serialize_user(account)
        user_data["kpis"] = {
            "work_items": work_items,
            "pages": len(account.page_permissions or {}),
        }
        if role == "ASSEMBLY_MANAGER":
            unit_code = account.assembly_unit_code.strip().upper()
            unit = next((item for item in module["assembly_units"] if item["code"] == unit_code), None)
            if unit is None:
                unit = {
                    "code": unit_code,
                    "name": unit_code.replace("_", " ").title(),
                    "route": f"/assembly-dashboard?assembly_unit={unit_code}",
                    "users": [],
                }
                module["assembly_units"].append(unit)
            unit["users"].append(user_data)
        else:
            module["users"].append(user_data)

    if user.roles == ["HEAD_ADMIN"]:
        for module in grouped_modules.values():
            module["route"] = "/admin/operations"
            for unit in module.get("assembly_units", []):
                unit["route"] = "/admin/operations"

    return {
        "users": {"total": total_users, "active": active_users, "inactive": total_users - active_users},
        "operations": operation_totals,
        "modules": list(grouped_modules.values()),
    }


@router.get("/roles")
async def roles(user: CurrentUser = Depends(require_admin)) -> list[dict[str, str]]:
    if user.roles == ["HEAD_ADMIN"]:
        return HEAD_ADMIN_ROLES
    return MANAGED_ROLES


@router.get("/site-hierarchy/projects")
async def list_site_projects(
    user: CurrentUser = Depends(require_admin_or_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> list[dict]:
    projects = (await uow.session.scalars(select(AssemblyProjectModel).order_by(AssemblyProjectModel.project_code))).all()
    result = []
    for project in projects:
        units = (await uow.session.scalars(select(AssemblyUnitModel).where(
            AssemblyUnitModel.project_id == project.id
        ).order_by(AssemblyUnitModel.unit_code))).all()
        codes = [unit.unit_code for unit in units]
        order_count, completed, planned = (await uow.session.execute(select(
            func.count(AssemblyOrderModel.id), func.coalesce(func.sum(AssemblyOrderModel.completed_quantity), 0),
            func.coalesce(func.sum(AssemblyOrderModel.planned_quantity), 0),
        ).where(AssemblyOrderModel.assembly_unit_code.in_(codes) if codes else AssemblyOrderModel.id.is_(None)))).one()
        completion = round(float(completed) / float(planned) * 100, 1) if planned else 0
        result.append({**_site_project_dict(project), "unit_count": len(units), "assembly_order_count": int(order_count),
            "completed_quantity": float(completed), "planned_quantity": float(planned), "completion_percent": completion,
            "units": [{"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name,
                "description": unit.description, "status": unit.status} for unit in units]})
    return result


@router.get("/site-hierarchy/my-workspace")
async def site_engineer_workspace(
    user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow),
) -> dict:
    if user.raw_claims.get("account_role") != "SITE_ENGINEER" or not user.staff_account_id:
        raise HTTPException(403, "Site Engineer workspace required")
    rows = (await uow.session.execute(
        select(AssemblyUnitModel, AssemblyProjectModel)
        .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.assembly_unit_id == AssemblyUnitModel.id)
        .outerjoin(AssemblyProjectModel, AssemblyProjectModel.id == AssemblyUnitModel.project_id)
        .where(SiteEngineerUnitAssignmentModel.site_engineer_account_id == uuid.UUID(user.staff_account_id),
            SiteEngineerUnitAssignmentModel.is_active.is_(True), AssemblyUnitModel.status == "ACTIVE",
            AssemblyUnitModel.project_id.is_not(None))
        .order_by(AssemblyProjectModel.project_code, AssemblyUnitModel.unit_code)
    )).all()
    units = [{"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name,
        "project": _site_project_dict(project) if project else None} for unit, project in rows]
    unit_codes = [item["code"] for item in units]
    count = int(await uow.session.scalar(select(func.count()).select_from(AssemblyOrderModel).where(
        AssemblyOrderModel.assembly_unit_code.in_(unit_codes) if unit_codes else AssemblyOrderModel.id.is_(None)
    )) or 0)
    return {"units": units, "project_count": len({item["project"]["id"] for item in units if item["project"]}),
        "assembly_order_count": count}


@router.post("/site-hierarchy/projects", status_code=status.HTTP_201_CREATED)
async def create_site_project(
    payload: ProjectCreate, request: Request, user: CurrentUser = Depends(require_site_manager),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    if uow.session.bind.dialect.name == "postgresql":
        await uow.session.execute(select(func.pg_advisory_xact_lock(7213291)))
    else:
        await uow.session.execute(select(AssemblyProjectModel.id).with_for_update())
    codes = (await uow.session.scalars(select(AssemblyProjectModel.project_code))).all()
    numbers = [int(m.group(1)) for code in codes if (m := re.fullmatch(r"PRJ-(\d+)", code or ""))]
    project = AssemblyProjectModel(
        project_code=f"PRJ-{max(numbers, default=0) + 1:03d}", name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        customer_name=(payload.customer_name or "").strip() or None,
        start_date=payload.start_date, expected_completion_date=payload.expected_completion_date,
        status=payload.status.strip().upper(), created_by_account_id=uuid.UUID(user.staff_account_id),
    )
    if project.status not in {"PLANNED", "ACTIVE", "ON_HOLD", "COMPLETED", "CANCELLED"}:
        raise HTTPException(422, "Unsupported project status")
    uow.session.add(project)
    await uow.commit()
    request.state.audit_action = "PROJECT_CREATED"
    return _site_project_dict(project)


@router.patch("/site-hierarchy/projects/{project_id}")
async def update_site_project(
    project_id: uuid.UUID, payload: ProjectUpdate, request: Request,
    user: CurrentUser = Depends(require_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> dict:
    project = await uow.session.get(AssemblyProjectModel, project_id, with_for_update=True)
    if project is None:
        raise HTTPException(404, "Project not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        if key == "status":
            value = value.strip().upper()
            if value not in {"PLANNED", "ACTIVE", "ON_HOLD", "COMPLETED", "CANCELLED"}:
                raise HTTPException(422, "Unsupported project status")
        elif isinstance(value, str):
            value = value.strip() or None
        setattr(project, key, value)
    project.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await uow.commit()
    request.state.audit_action = "PROJECT_UPDATED"
    return _site_project_dict(project)


@router.get("/site-hierarchy/units")
async def list_site_units(
    user: CurrentUser = Depends(require_admin_or_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> list[dict]:
    query = select(AssemblyUnitModel, AssemblyProjectModel).outerjoin(
        AssemblyProjectModel, AssemblyUnitModel.project_id == AssemblyProjectModel.id
    ).order_by(AssemblyUnitModel.unit_code)
    rows = (await uow.session.execute(query)).all()
    result = []
    for unit, project in rows:
        assignments = (await uow.session.execute(
            select(UserAccountModel.id, UserAccountModel.username, UserAccountModel.full_name)
            .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.site_engineer_account_id == UserAccountModel.id)
            .where(SiteEngineerUnitAssignmentModel.assembly_unit_id == unit.id,
                SiteEngineerUnitAssignmentModel.is_active.is_(True), UserAccountModel.status == "ACTIVE")
        )).all()
        result.append({"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name,
            "description": unit.description, "status": unit.status,
            "project": _site_project_dict(project) if project else None,
            "engineers": [{"id": str(row.id), "username": row.username, "full_name": row.full_name} for row in assignments]})
    return result


@router.post("/site-hierarchy/projects/{project_id}/units", status_code=status.HTTP_201_CREATED)
async def create_site_unit(
    project_id: uuid.UUID, payload: SiteUnitCreate, request: Request,
    user: CurrentUser = Depends(require_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> dict:
    project = await uow.session.get(AssemblyProjectModel, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    if uow.session.bind.dialect.name == "postgresql":
        await uow.session.execute(select(func.pg_advisory_xact_lock(7213292)))
    codes = (await uow.session.scalars(select(AssemblyUnitModel.unit_code).with_for_update())).all()
    numbers = [int(m.group(1)) for code in codes if (m := re.fullmatch(r"UNIT-(\d+)", code or "", re.I))]
    unit = AssemblyUnitModel(unit_code=f"UNIT-{max(numbers, default=0) + 1:03d}",
        unit_name=payload.unit_name.strip(), description=(payload.description or "").strip() or None,
        project_id=project.id, status="ACTIVE")
    uow.session.add(unit)
    await uow.commit()
    request.state.audit_action = "ASSEMBLY_UNIT_CREATED"
    return {"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name,
        "description": unit.description, "status": unit.status, "project_id": str(project.id)}


@router.patch("/site-hierarchy/units/{unit_id}")
async def update_site_unit(
    unit_id: uuid.UUID, payload: SiteUnitUpdate, request: Request,
    user: CurrentUser = Depends(require_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> dict:
    unit = await uow.session.get(AssemblyUnitModel, unit_id, with_for_update=True)
    if unit is None:
        raise HTTPException(404, "Assembly unit not found")
    values = payload.model_dump(exclude_unset=True)
    if "project_id" in values:
        project_id = values.pop("project_id")
        if project_id is None:
            raise HTTPException(422, "A unit must belong to a project")
        project = await uow.session.get(AssemblyProjectModel, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        if unit.project_id != project.id:
            assigned = await uow.session.scalar(select(SiteEngineerUnitAssignmentModel.id).where(
                SiteEngineerUnitAssignmentModel.assembly_unit_id == unit.id,
                SiteEngineerUnitAssignmentModel.is_active.is_(True)).limit(1))
            if assigned:
                raise HTTPException(409, "Remove active engineer assignments before moving a unit to another project")
            unit.project_id = project.id
    for key, value in values.items():
        if key == "status":
            value = value.strip().upper()
            if value not in {"ACTIVE", "INACTIVE"}:
                raise HTTPException(422, "Status must be ACTIVE or INACTIVE")
        elif isinstance(value, str):
            value = value.strip() or None
        setattr(unit, key, value)
    unit.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await uow.commit()
    request.state.audit_action = "ASSEMBLY_UNIT_UPDATED"
    return {"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name,
        "description": unit.description, "status": unit.status,
        "project_id": str(unit.project_id) if unit.project_id else None}


@router.get("/site-hierarchy/engineers")
async def list_site_engineers(
    user: CurrentUser = Depends(require_admin_or_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> list[dict]:
    accounts = (await uow.session.scalars(select(UserAccountModel).where(
        func.upper(UserAccountModel.role) == "SITE_ENGINEER"
    ).order_by(UserAccountModel.full_name))).all()
    results = []
    for account in accounts:
        assigned = (await uow.session.execute(
            select(AssemblyUnitModel.id, AssemblyUnitModel.unit_code, AssemblyUnitModel.unit_name,
                AssemblyProjectModel.id.label("project_id"), AssemblyProjectModel.project_code, AssemblyProjectModel.name.label("project_name"))
            .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.assembly_unit_id == AssemblyUnitModel.id)
            .outerjoin(AssemblyProjectModel, AssemblyProjectModel.id == AssemblyUnitModel.project_id)
            .where(SiteEngineerUnitAssignmentModel.site_engineer_account_id == account.id,
                SiteEngineerUnitAssignmentModel.is_active.is_(True))
        )).all()
        results.append({**serialize_user(account), "assignments": [
            {"unit_id": str(row.id), "unit_code": row.unit_code, "unit_name": row.unit_name,
             "project_id": str(row.project_id) if row.project_id else None,
             "project_code": row.project_code, "project_name": row.project_name} for row in assigned
        ]})
    return results


@router.post("/site-hierarchy/engineers", status_code=status.HTTP_201_CREATED)
async def create_site_engineer(
    payload: SiteEngineerCreate, request: Request, user: CurrentUser = Depends(require_site_manager),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    units = (await uow.session.scalars(select(AssemblyUnitModel).where(
        AssemblyUnitModel.id.in_(payload.assembly_unit_ids), AssemblyUnitModel.status == "ACTIVE",
        AssemblyUnitModel.project_id.is_not(None),
    ))).all()
    if len({unit.id for unit in units}) != len(set(payload.assembly_unit_ids)):
        raise HTTPException(422, "Select active units that belong to a project")
    duplicate = await uow.session.scalar(select(UserAccountModel.id).where(or_(
        func.lower(UserAccountModel.username) == payload.username.strip().lower(),
        func.lower(UserAccountModel.email) == payload.email.strip().lower(),
    )).limit(1))
    supplier_duplicate = await uow.session.scalar(select(SupplierUserModel.id).where(
        func.lower(SupplierUserModel.username) == payload.username.strip().lower()
    ).limit(1))
    if duplicate or supplier_duplicate:
        raise HTTPException(409, "Username or email already exists")
    account = UserAccountModel(employee_id=generate_employee_id(), username=payload.username.strip(),
        full_name=payload.full_name.strip(), email=payload.email.strip().lower(), password_hash=hash_password(payload.password),
        role="SITE_ENGINEER", created_by_account_id=uuid.UUID(user.staff_account_id), applications=["WMS"],
        page_permissions={}, status="ACTIVE")
    uow.session.add(account)
    await uow.session.flush()
    for unit in units:
        uow.session.add(SiteEngineerUnitAssignmentModel(site_engineer_account_id=account.id,
            assembly_unit_id=unit.id, assigned_by_account_id=uuid.UUID(user.staff_account_id), is_active=True))
    await uow.commit()
    request.state.audit_action = "SITE_ENGINEER_CREATED"
    return {**serialize_user(account), "assignments": [{"unit_id": str(unit.id), "unit_code": unit.unit_code,
        "unit_name": unit.unit_name, "project_id": str(unit.project_id)} for unit in units]}


@router.patch("/site-hierarchy/engineers/{engineer_id}")
async def update_site_engineer(
    engineer_id: uuid.UUID, payload: SiteEngineerUpdate, request: Request,
    user: CurrentUser = Depends(require_site_manager), uow: UnitOfWork = Depends(get_uow),
) -> dict:
    account = await uow.session.get(UserAccountModel, engineer_id, with_for_update=True)
    if account is None or account.role.strip().upper() != "SITE_ENGINEER":
        raise HTTPException(404, "Site Engineer not found")
    revoke = False
    if payload.email is not None:
        duplicate = await uow.session.scalar(select(UserAccountModel.id).where(
            UserAccountModel.id != account.id, func.lower(UserAccountModel.email) == payload.email.strip().lower()).limit(1))
        if duplicate:
            raise HTTPException(409, "Email already exists")
        account.email = payload.email.strip().lower()
    if payload.username is not None:
        duplicate = await uow.session.scalar(select(UserAccountModel.id).where(
            UserAccountModel.id != account.id,
            func.lower(UserAccountModel.username) == payload.username.strip().lower()).limit(1))
        supplier_duplicate = await uow.session.scalar(select(SupplierUserModel.id).where(
            func.lower(SupplierUserModel.username) == payload.username.strip().lower()).limit(1))
        if duplicate or supplier_duplicate:
            raise HTTPException(409, "Username already exists")
        account.username = payload.username.strip()
        revoke = True
    if payload.full_name is not None:
        account.full_name = payload.full_name.strip()
    if payload.password is not None:
        account.password_hash = hash_password(payload.password)
        revoke = True
    if payload.status is not None:
        next_status = payload.status.strip().upper()
        if next_status not in {"ACTIVE", "INACTIVE"}:
            raise HTTPException(422, "Status must be ACTIVE or INACTIVE")
        account.status = next_status
        revoke = revoke or next_status == "INACTIVE"
    if payload.assembly_unit_ids is not None:
        units = (await uow.session.scalars(select(AssemblyUnitModel).where(
            AssemblyUnitModel.id.in_(payload.assembly_unit_ids), AssemblyUnitModel.status == "ACTIVE",
            AssemblyUnitModel.project_id.is_not(None),
        ))).all()
        if len({unit.id for unit in units}) != len(set(payload.assembly_unit_ids)):
            raise HTTPException(422, "Select active units that belong to a project")
        existing = (await uow.session.scalars(select(SiteEngineerUnitAssignmentModel).where(
            SiteEngineerUnitAssignmentModel.site_engineer_account_id == account.id).with_for_update())).all()
        desired = set(payload.assembly_unit_ids)
        by_unit = {row.assembly_unit_id: row for row in existing}
        for row in existing:
            if row.is_active and row.assembly_unit_id not in desired:
                row.is_active = False
        for unit_id in desired:
            if unit_id in by_unit:
                by_unit[unit_id].is_active = True
                by_unit[unit_id].assigned_by_account_id = uuid.UUID(user.staff_account_id)
            else:
                uow.session.add(SiteEngineerUnitAssignmentModel(site_engineer_account_id=account.id,
                    assembly_unit_id=unit_id, assigned_by_account_id=uuid.UUID(user.staff_account_id), is_active=True))
        revoke = True
    if revoke:
        account.auth_token_hash = None
        account.auth_token_expires_at = None
        await revoke_account_sessions(uow.session, account.id, "STAFF")
    account.updated_at = datetime.now(timezone.utc)
    await uow.commit()
    request.state.audit_action = "SITE_ENGINEER_UPDATED" if payload.status is None else f"SITE_ENGINEER_{payload.status.upper()}"
    return serialize_user(account)


@router.get("/assembly-units")
async def assembly_units(
    _: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> list[dict]:
    rows = (await uow.session.execute(
        select(AssemblyUnitModel).order_by(AssemblyUnitModel.unit_code)
    )).scalars().all()
    return [
        {
            "id": str(unit.id),
            "code": unit.unit_code,
            "name": unit.unit_name,
            "description": unit.description,
            "status": unit.status,
        }
        for unit in rows
    ]


@router.get("/audit-logs")
async def audit_logs(
    module: str | None = Query(default=None, max_length=64),
    actor: str | None = Query(default=None, max_length=128),
    action: str | None = Query(default=None, max_length=32),
    result: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    conditions = []
    if user.roles == ["HEAD_ADMIN"]:
        conditions.append(SystemAuditLogModel.module.in_(
            ("GATE", "GRN", "WAREHOUSE", "ASSEMBLY", "DOCK", "DISPATCH", "ASN", "SUPPLIERS", "REPORTS")
        ))
    if module:
        conditions.append(func.upper(SystemAuditLogModel.module) == module.strip().upper())
    if actor:
        conditions.append(SystemAuditLogModel.actor_username.ilike(f"%{actor.strip()}%"))
    if action:
        conditions.append(func.upper(SystemAuditLogModel.action) == action.strip().upper())
    if result:
        conditions.append(func.upper(SystemAuditLogModel.result) == result.strip().upper())
    total = int((await uow.session.execute(
        select(func.count()).select_from(SystemAuditLogModel).where(*conditions)
    )).scalar_one())
    rows = (await uow.session.execute(
        select(SystemAuditLogModel)
        .where(*conditions)
        .order_by(desc(SystemAuditLogModel.occurred_at))
        .limit(limit)
        .offset(offset)
    )).scalars().all()
    return {
        "total": total,
        "items": [
            {
                "id": str(row.id),
                "actor_username": row.actor_username,
                "actor_employee_id": row.actor_employee_id,
                "actor_roles": row.actor_roles,
                "module": row.module,
                "action": row.action,
                "request_path": row.request_path,
                "target_reference": row.target_reference,
                "status_code": row.status_code,
                "result": row.result,
                "request_id": None if user.roles == ["HEAD_ADMIN"] else row.request_id,
                "ip_address": None if user.roles == ["HEAD_ADMIN"] else row.ip_address,
                "occurred_at": row.occurred_at,
            }
            for row in rows
        ],
    }


@router.post("/assembly-units", status_code=status.HTTP_201_CREATED)
async def create_assembly_unit(
    payload: AssemblyUnitCreate,
    _: CurrentUser = Depends(require_legacy_unit_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    existing_codes = (await uow.session.execute(
        select(AssemblyUnitModel.unit_code).order_by(AssemblyUnitModel.unit_code).with_for_update()
    )).scalars().all()
    sequence_numbers = [
        int(match.group(1))
        for value in existing_codes
        if (match := re.fullmatch(r"UNIT-(\d+)", (value or "").strip().upper()))
    ]
    next_number = max(sequence_numbers, default=0) + 1
    code = f"UNIT-{next_number:02d}"
    unit = AssemblyUnitModel(
        unit_code=code,
        unit_name=payload.unit_name.strip(),
        description=(payload.description or "").strip() or None,
        status="ACTIVE",
    )
    uow.session.add(unit)
    await uow.commit()
    return {"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name, "description": unit.description, "status": unit.status}


@router.patch("/assembly-units/{unit_id}")
async def update_assembly_unit(
    unit_id: uuid.UUID,
    payload: AssemblyUnitUpdate,
    _: CurrentUser = Depends(require_legacy_unit_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    unit = await uow.session.get(AssemblyUnitModel, unit_id)
    if unit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assembly unit not found")
    if payload.unit_name is not None:
        unit.unit_name = payload.unit_name.strip()
    if payload.description is not None:
        unit.description = payload.description.strip() or None
    if payload.status is not None:
        normalized_status = payload.status.strip().upper()
        if normalized_status not in {"ACTIVE", "INACTIVE"}:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Status must be ACTIVE or INACTIVE")
        unit.status = normalized_status
    await uow.commit()
    return {"id": str(unit.id), "code": unit.unit_code, "name": unit.unit_name, "description": unit.description, "status": unit.status}


@router.get("/users")
async def users(
    user: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> list[dict]:
    creator = aliased(UserAccountModel)
    query = select(UserAccountModel, creator.username, SupplierModel.supplier_name).outerjoin(
        creator, creator.id == UserAccountModel.created_by_account_id,
    ).outerjoin(
        SupplierModel, SupplierModel.id == UserAccountModel.supplier_organization_id,
    ).order_by(UserAccountModel.created_at.desc())
    if user.roles == ["HEAD_ADMIN"]:
        query = query.where(UserAccountModel.role.in_(HEAD_ADMIN_MANAGED_STAFF_ROLES | SUPPLIER_ROLES))
    results = []
    for account, username, organization in (await uow.session.execute(query)).all():
        assigned = []
        if account.role.strip().upper() == "SITE_ENGINEER":
            assigned = (await uow.session.execute(
                select(AssemblyUnitModel.unit_code, AssemblyUnitModel.unit_name,
                    AssemblyProjectModel.project_code, AssemblyProjectModel.name)
                .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.assembly_unit_id == AssemblyUnitModel.id)
                .outerjoin(AssemblyProjectModel, AssemblyProjectModel.id == AssemblyUnitModel.project_id)
                .where(SiteEngineerUnitAssignmentModel.site_engineer_account_id == account.id,
                    SiteEngineerUnitAssignmentModel.is_active.is_(True))
            )).all()
        results.append({**serialize_user(account), "created_by": username, "organization": organization,
            "assignments": [{"unit_code": row.unit_code, "unit_name": row.unit_name,
                "project_code": row.project_code, "project_name": row.name} for row in assigned]})
    return results


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    user: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    role = payload.role.strip().upper().replace(" ", "_")
    if role == "SAFETY_ENGINEER" and user.roles != ["HEAD_ADMIN"]:
        raise HTTPException(403, "Only Head Admin can provision Safety Engineers")
    if user.roles == ["HEAD_ADMIN"] and role not in HEAD_ADMIN_ASSIGNABLE_ROLES:
        raise HTTPException(status_code=403, detail="Role is outside your delegated scope")
    if user.roles == ["HEAD_ADMIN"] and any(page.strip().lower().startswith("/admin") for page in payload.page_permissions):
        raise HTTPException(status_code=403, detail="Administrative page grants are outside your delegated scope")
    if role not in ASSIGNABLE_ROLES:
        raise HTTPException(status_code=422, detail="Unsupported role")
    if user.roles == ["HEAD_ADMIN"] and payload.assembly_unit_code:
        raise HTTPException(status_code=403, detail="Assembly unit assignments are outside your delegated scope")
    if role == "SITE_MANAGER" and await uow.session.scalar(
        select(UserAccountModel.id).where(UserAccountModel.role == "SITE_MANAGER").limit(1)
    ):
        raise HTTPException(409, detail="A primary Site Manager already exists")
    duplicate = await uow.session.execute(
        select(UserAccountModel.id).where(
            or_(
                func.lower(UserAccountModel.username) == payload.username.strip().lower(),
                func.lower(UserAccountModel.email) == payload.email.strip().lower(),
            )
        )
    )
    if duplicate.first():
        raise HTTPException(status_code=409, detail="Username or email already exists")

    if role == "SUPPLIER":
        sup_dup = await uow.session.execute(
            select(SupplierUserModel.id).where(
                func.lower(SupplierUserModel.username) == payload.username.strip().lower()
            )
        )
        if sup_dup.first():
            raise HTTPException(status_code=409, detail="Supplier username already exists")

        contact_dup = await uow.session.execute(
            select(SupplierContactModel.id).where(
                func.lower(SupplierContactModel.primary_email) == payload.email.strip().lower()
            )
        )
        if contact_dup.first():
            raise HTTPException(status_code=409, detail="Supplier contact email already exists")

    account = UserAccountModel(
        employee_id=generate_employee_id(),
        username=payload.username.strip(),
        full_name=payload.full_name.strip(),
        email=payload.email.strip().lower(),
        password_hash=hash_password(payload.password),
        role=role,
        created_by_account_id=uuid.UUID(user.staff_account_id) if user.roles == ["HEAD_ADMIN"] else None,
        shift_name=(payload.shift_name or "").strip() or None,
        assembly_unit_code=(payload.assembly_unit_code or "").strip().upper() or None,
        applications=["HSE"] if role == "SAFETY_ENGINEER" else ["WMS"],
        page_permissions={} if role == "SAFETY_ENGINEER" else payload.page_permissions,
        status="ACTIVE",
    )
    uow.session.add(account)
    if role == "SUPPLIER":
        supplier_id = uuid.uuid4()
        supplier_code = f"SUP-{account.employee_id.removeprefix('EMP-')}"
        now_dt = datetime.now()
        supplier = SupplierModel(
            id=supplier_id,
            supplier_name=payload.full_name.strip(),
            registered_company_name=f"{payload.full_name.strip()} ({account.employee_id})",
            vendor_type="MANUFACTURER",
            category=["GENERAL"],
            industry="GENERAL",
            gstin=f"AUTO-{uuid.uuid4().hex[:12].upper()}",
            supplier_code=supplier_code,
            rating=Decimal("0.0"),
            performance_score=Decimal("0.0"),
            created_at=now_dt,
            updated_at=now_dt,
            status="Active",
        )
        uow.session.add(supplier)
        uow.session.add(
            SupplierUserModel(
                id=uuid.uuid4(),
                supplier_id=supplier_id,
                username=account.username,
                password_hash=account.password_hash,
                must_change_password=False,
            )
        )
        uow.session.add(
            SupplierContactModel(
                id=uuid.uuid4(),
                supplier_id=supplier_id,
                primary_contact_name=payload.full_name.strip(),
                primary_email=payload.email.strip().lower(),
            )
        )
    try:
        await uow.commit()
    except IntegrityError as exc:
        await uow.rollback()
        logger.warning("Integrity constraint error creating user: %s", exc)
        raise HTTPException(status_code=409, detail="Username, email, or supplier identity conflict")
    except Exception as exc:
        await uow.rollback()
        logger.exception("Unexpected error creating user: %s", exc)
        raise HTTPException(status_code=500, detail=f"Failed to create user: {str(exc)}")
    return serialize_user(account)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    request.state.audit_target_reference = str(user_id)
    account = await uow.session.get(UserAccountModel, user_id, with_for_update=True)
    if not account:
        raise HTTPException(status_code=404, detail="User not found")
    account_role_key = account.role.strip().upper().replace(" ", "_")
    if is_reserved_administrative_role(account.role):
        raise HTTPException(status_code=403, detail="This account role requires a dedicated management workflow")
    current_account = is_current_account(account, current_user)
    existing_role = account_role_key
    next_role = payload.role.strip().upper().replace(" ", "_") if payload.role is not None else existing_role
    if "SAFETY_ENGINEER" in {existing_role, next_role} and (
        current_user.roles != ["HEAD_ADMIN"] or existing_role != next_role or payload.page_permissions
    ):
        raise HTTPException(403, "Safety Engineer accounts are managed by Head Admin within HSE")
    if current_user.roles == ["HEAD_ADMIN"] and (account.role not in HEAD_ADMIN_MANAGED_STAFF_ROLES or next_role not in HEAD_ADMIN_MANAGED_STAFF_ROLES):
        raise HTTPException(status_code=403, detail="Account is outside your delegated scope")
    if current_user.roles == ["HEAD_ADMIN"] and payload.assembly_unit_code is not None:
        raise HTTPException(status_code=403, detail="Assembly unit assignments are outside your delegated scope")
    allowed_role_assignments = HEAD_ADMIN_ASSIGNABLE_ROLES if current_user.roles == ["HEAD_ADMIN"] else ASSIGNABLE_ROLES
    if payload.role is not None and next_role not in allowed_role_assignments:
        raise HTTPException(status_code=422, detail="Unsupported role")
    if next_role in {"ASSEMBLY_MANAGER", "QUALITY", "DISPATCH"} and (payload.status or "").strip().upper() == "ACTIVE":
        raise HTTPException(status_code=422, detail="This role is no longer assignable")
    normalized_permissions = (
        {key: access.upper() for key, access in payload.page_permissions.items()}
        if payload.page_permissions is not None else None
    )
    if current_user.roles == ["HEAD_ADMIN"] and any(
        page.strip().lower().startswith("/admin") for page in (normalized_permissions or {})
    ):
        raise HTTPException(status_code=403, detail="Administrative page grants are outside your delegated scope")
    permissions_changed = normalized_permissions is not None and normalized_permissions != (account.page_permissions or {})
    if current_account and (next_role != existing_role or permissions_changed):
        raise HTTPException(status_code=403, detail="You cannot change your own role or permissions")
    if (
        next_role != existing_role or permissions_changed or payload.password is not None
        or payload.username is not None or payload.email is not None
        or (payload.status or "").strip().upper() == "INACTIVE"
    ):
        recovery_use = await uow.session.scalar(select(UserAccountModel.id).where(
            UserAccountModel.system_admin_recovery_id == user_id
        ).limit(1))
        if recovery_use is not None:
            raise HTTPException(status_code=409, detail="The designated System Admin recovery account is protected")
    revoke_access = next_role != existing_role or permissions_changed or payload.password is not None
    supplier_user = (await uow.session.execute(
        select(SupplierUserModel).where(
            func.lower(SupplierUserModel.username) == account.username.lower()
        ).with_for_update()
    )).scalars().first()
    if payload.username is not None or payload.email is not None:
        username = (payload.username or account.username).strip()
        email = (payload.email or account.email).strip().lower()
        duplicate = await uow.session.execute(
            select(UserAccountModel.id).where(
                UserAccountModel.id != account.id,
                or_(
                    func.lower(UserAccountModel.username) == username.lower(),
                    func.lower(UserAccountModel.email) == email,
                ),
            )
        )
        if duplicate.first():
            raise HTTPException(status_code=409, detail="Username or email already exists")
        account.username = username
        account.email = email
        if supplier_user is not None:
            supplier_user.username = username
            supplier_contact = (await uow.session.execute(
                select(SupplierContactModel).where(SupplierContactModel.supplier_id == supplier_user.supplier_id)
            )).scalars().first()
            if supplier_contact is not None:
                supplier_contact.primary_email = email
    if payload.full_name is not None:
        account.full_name = payload.full_name.strip()
        if supplier_user is not None:
            supplier = await uow.session.get(SupplierModel, supplier_user.supplier_id)
            if supplier is not None:
                supplier.supplier_name = account.full_name
    if payload.role is not None:
        account.role = next_role
    if payload.shift_name is not None:
        account.shift_name = payload.shift_name.strip() or None
    if payload.assembly_unit_code is not None:
        account.assembly_unit_code = payload.assembly_unit_code.strip().upper() or None
    if account.role.strip().upper().replace(" ", "_") == "ASSEMBLY_MANAGER" and not account.assembly_unit_code:
        raise HTTPException(status_code=422, detail="Assembly unit code is required for Assembly Managers")
    if account.role.strip().upper().replace(" ", "_") == "ASSEMBLY_MANAGER":
        unit = (await uow.session.execute(
            select(AssemblyUnitModel.id).where(
                func.upper(AssemblyUnitModel.unit_code) == account.assembly_unit_code.upper()
            )
        )).first()
        if not unit:
            raise HTTPException(status_code=422, detail="Selected Assembly Unit does not exist")
    if payload.status is not None:
        next_status = payload.status.strip().upper()
        if next_status not in {"ACTIVE", "INACTIVE"}:
            raise HTTPException(status_code=422, detail="Status must be ACTIVE or INACTIVE")
        if current_account and next_status == "INACTIVE":
            raise HTTPException(status_code=422, detail="You cannot deactivate your own account")
        revoke_access = revoke_access or next_status == "INACTIVE" or next_status != account.status
        account.status = next_status
        if supplier_user is not None:
            supplier = await uow.session.get(SupplierModel, supplier_user.supplier_id)
            if supplier is not None:
                supplier.status = "Active" if next_status == "ACTIVE" else "Inactive"
    if payload.password is not None:
        account.password_hash = hash_password(payload.password)
        if supplier_user is not None:
            supplier_user.password_hash = account.password_hash
    if normalized_permissions is not None:
        if any(access not in {"READ", "WRITE"} for access in normalized_permissions.values()):
            raise HTTPException(status_code=422, detail="Page access must be READ or WRITE")
        account.page_permissions = normalized_permissions
    if revoke_access:
        account.auth_token_hash = None
        account.auth_token_expires_at = None
        await revoke_account_sessions(uow.session, account.id, "STAFF")
        if supplier_user is not None:
            supplier_user.auth_token_hash = None
            supplier_user.auth_token_expires_at = None
            await revoke_account_sessions(uow.session, supplier_user.id, "SUPPLIER")
    account.updated_at = datetime.now(account.updated_at.tzinfo or timezone.utc) if account.updated_at else datetime.now(timezone.utc)
    await uow.commit()
    if revoke_access:
        request.state.audit_action = "ACCOUNT_ACCESS_REVOKED"
    return serialize_user(account)
