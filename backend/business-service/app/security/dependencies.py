"""
FastAPI dependency-injection helpers for authentication and RBAC authorization.
Supports explicit test-only mock identities and persisted local sessions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config.settings import Settings, get_settings
from app.security.account_sessions import require_eligible_supplier, resolve_persisted_session, supplier_directory_account
from app.security.administrative_policy import SUPPLIER_ROLES, is_reserved_administrative_role
from app.security.supplier_scope import MANAGED_SUPPLIER_TOKEN_PREFIX, permits_managed_supplier_request
from app.security.jwt import TokenValidationError, decode_and_validate
from app.security.system_admin_scope import (
    SAFETY_ENGINEER_TOKEN_PREFIX, permits_safety_engineer_request,
    HEAD_ADMIN_TOKEN_PREFIX, SYSTEM_ADMIN_TOKEN_PREFIX, permits_head_admin_request, permits_system_admin_request,
)

logger = logging.getLogger(__name__)
_bearer_scheme = HTTPBearer(auto_error=False)


def _supplier_material_permissions(page_permissions: dict[str, str]) -> list[str]:
    access = str(page_permissions.get("/supplier-materials", "")).upper()
    if access == "WRITE":
        return ["material:read", "material:write"]
    if access == "READ":
        return ["material:read"]
    return []


def is_test_bypass_enabled(settings: Any) -> bool:
    """
    Evaluate whether test-header authentication bypass is strictly permitted.
    STRICTLY disallowed if:
    1. settings.environment is not 'test'
    2. settings.is_production_like (prod, production, staging)
    3. settings.force_https is enabled
    4. trusted_hosts contains any non-local/non-test hostnames
    """
    env = str(getattr(settings, "environment", "")).lower()
    if env != "test":
        return False
    if getattr(settings, "is_production_like", False) or env in {"prod", "production", "staging"}:
        return False
    if getattr(settings, "force_https", False):
        return False
    trusted = getattr(settings, "trusted_hosts", []) or []
    if any(h not in {"localhost", "127.0.0.1", "testserver"} for h in trusted):
        return False
    return True


@dataclass(frozen=True)
class CurrentUser:
    subject: str
    username: str
    roles: list[str]
    permissions: list[str]
    raw_claims: dict
    session_id: str | None = None
    token_hash: str | None = None
    staff_account_id: str | None = None


async def _resolve_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    *,
    strict_session: bool = False,
) -> CurrentUser:
    settings = get_settings()

    # 1. Check custom proxy/test headers (X-User-Roles, X-User-Role, X-User-Name, X-User-Id)
    roles_hdr = (
        request.headers.get("X-User-Roles")
        or request.headers.get("x-user-roles")
        or request.headers.get("X-User-Role")
        or request.headers.get("x-user-role")
    )
    is_system_credential = credentials is not None and credentials.credentials.startswith(
        (SYSTEM_ADMIN_TOKEN_PREFIX, HEAD_ADMIN_TOKEN_PREFIX, MANAGED_SUPPLIER_TOKEN_PREFIX, SAFETY_ENGINEER_TOKEN_PREFIX)
    )
    if not (strict_session or is_system_credential) and roles_hdr and is_test_bypass_enabled(settings):
        logger.warning("SECURITY: Test-header authentication bypass invoked for role(s): %s", roles_hdr)
        roles = [r.strip() for r in roles_hdr.split(",") if r.strip()]
        user_name = request.headers.get("X-User-Name") or request.headers.get("x-user-name") or request.headers.get("X-User-Username") or request.headers.get("x-user-username") or "test_user"
        user_id = request.headers.get("X-User-Id") or request.headers.get("x-user-id") or request.headers.get("X-User-Subject") or request.headers.get("x-user-subject") or user_name
        warehouse_code = request.headers.get("X-Warehouse-Code") or request.headers.get("x-warehouse-code") or request.headers.get("X-User-Warehouse-Code") or request.headers.get("x-user-warehouse-code")
        warehouse_ref_id = request.headers.get("X-Warehouse-Id") or request.headers.get("x-warehouse-id") or request.headers.get("X-User-Warehouse-Id") or request.headers.get("x-user-warehouse-id")
        emp_id = request.headers.get("X-Employee-Id") or request.headers.get("x-employee-id") or request.headers.get("X-User-Employee-Id") or request.headers.get("x-user-employee-id") or user_id
        claims = {}
        if warehouse_code:
            claims["warehouse_code"] = warehouse_code
        if warehouse_ref_id:
            claims["warehouse_ref_id"] = warehouse_ref_id
        if emp_id:
            claims["employee_id"] = emp_id
        roles_upper = {r.upper() for r in roles}
        perms = []
        if "WAREHOUSE" in roles_upper or "WAREHOUSE_MANAGER" in roles_upper:
            perms.extend(["gate:read", "gate:write", "gate:approve", "gate:verify", "gate:entry:read", "gate:entry:create", "storage:read", "storage:write", "receiving:read", "receiving:write", "returns:read", "returns:write", "warehouse:read", "warehouse:write", "material:read", "material:write"])
        if "GATE_SECURITY" in roles_upper:
            # Gate security also operates the outbound gate queue.  These are
            # read/execute permissions for dispatches that have already passed
            # warehouse loading and final verification.
            perms.extend(["gate:read", "gate:write", "gate:entry:read", "gate:entry:create", "gate:entry:verify", "dispatch:read", "dispatch:execute"])
        if "WAREHOUSE_OPERATOR" in roles_upper:
            perms.extend(["warehouse:read", "warehouse:write", "storage:read", "putaway:execute", "pickup:execute"])
        if "WAREHOUSE_OPERATOR" in roles_upper:
            perms.extend(["warehouse:read", "storage:read", "putaway:execute", "pickup:execute"])
        if "ASSEMBLY" in roles_upper:
            perms.extend(["material_request:create", "material_request:read"])

        return CurrentUser(
            subject=user_id,
            username=user_name,
            roles=roles,
            permissions=list(set(perms)),
            raw_claims=claims,
        )

    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    token = credentials.credentials
    if token.startswith("supplier-db-token-"):
        from sqlalchemy import select
        from app.common.persistence.models import SupplierUserModel
        from app.database.session import AsyncSessionFactory

        session_token = token.removeprefix("supplier-db-token-")
        token_hash = hashlib.sha256(session_token.encode()).hexdigest()
        now_utc = datetime.now(timezone.utc)
        supplier_account = None
        session_row = None
        async with AsyncSessionFactory() as session:
            session_row = await resolve_persisted_session(session, token_hash, "SUPPLIER", now_utc)

            if session_row is not None:
                supplier_account = (await session.execute(
                    select(SupplierUserModel).where(SupplierUserModel.id == session_row.user_id)
                )).scalar_one_or_none()
            elif not strict_session:
                supplier_account = (
                    await session.execute(
                        select(SupplierUserModel).where(
                            SupplierUserModel.auth_token_hash.contains(token_hash),
                            SupplierUserModel.auth_token_expires_at > now_utc,
                        )
                    )
                ).scalar_one_or_none()
                if supplier_account and token_hash not in [h.strip() for h in (supplier_account.auth_token_hash or "").split(",") if h.strip()]:
                    supplier_account = None

            managed_account = None
            if supplier_account is not None:
                managed_account = await supplier_directory_account(
                    session, supplier_account.supplier_id, supplier_account.username,
                )
        if supplier_account is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")
        return CurrentUser(
            subject=str(supplier_account.id),
            username=supplier_account.username,
            roles=["SUPPLIER"],
            permissions=_supplier_material_permissions(managed_account.page_permissions or {}) if managed_account else [],
            raw_claims={"supplier_id": str(supplier_account.supplier_id)},
            session_id=str(session_row.id) if session_row else None,
            token_hash=token_hash,
        )

    # Enterprise authentication alignment (R02): Staff database sessions are validated
    # against user_session in all environments (production, staging, dev, local).
    system_token = token.startswith(SYSTEM_ADMIN_TOKEN_PREFIX)
    head_token = token.startswith(HEAD_ADMIN_TOKEN_PREFIX)
    supplier_team_token = token.startswith(MANAGED_SUPPLIER_TOKEN_PREFIX)
    safety_token = token.startswith(SAFETY_ENGINEER_TOKEN_PREFIX)
    if system_token or head_token or supplier_team_token or safety_token or token.startswith(("mock-jwt-db-user-", "db-session-", "staff-db-token-")):
        session_token = (
            token.removeprefix("mock-jwt-db-user-")
            .removeprefix("db-session-")
            .removeprefix("staff-db-token-")
        )
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from app.database.session import AsyncSessionFactory
        from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

        token_hash = hashlib.sha256(session_token.encode()).hexdigest()
        now_utc = datetime.now(timezone.utc)
        account = None
        session_row = None
        async with AsyncSessionFactory() as session:
            session_row = await resolve_persisted_session(session, token_hash, "STAFF", now_utc)

            if session_row is not None:
                result = await session.execute(
                    select(UserAccountModel)
                    .options(selectinload(UserAccountModel.warehouse))
                    .where(
                        UserAccountModel.id == session_row.user_id,
                        UserAccountModel.status == "ACTIVE",
                    )
                )
                account = result.scalar_one_or_none()
            elif not strict_session and not (system_token or head_token or supplier_team_token or safety_token):
                result = await session.execute(
                    select(UserAccountModel)
                    .options(selectinload(UserAccountModel.warehouse))
                    .where(
                        UserAccountModel.auth_token_hash.contains(token_hash),
                        UserAccountModel.status == "ACTIVE",
                        UserAccountModel.auth_token_expires_at > now_utc,
                    )
                )
                account = result.scalar_one_or_none()
                if account and token_hash not in [h.strip() for h in (account.auth_token_hash or "").split(",") if h.strip()]:
                    account = None
            if supplier_team_token and account:
                if not session_row or account.role not in SUPPLIER_ROLES or not account.supplier_organization_id:
                    raise HTTPException(status_code=401, detail="Supplier account is unavailable")
                await require_eligible_supplier(session, account.supplier_organization_id)
        if account:
            if safety_token or account.role == "SAFETY_ENGINEER":
                if (not safety_token or not session_row or account.role != "SAFETY_ENGINEER"
                        or not permits_safety_engineer_request(request.url.path, request.method)):
                    raise HTTPException(403, "Safety Engineer access is restricted to HSE")
                return CurrentUser(
                    subject=account.employee_id, username=account.username, roles=["SAFETY_ENGINEER"],
                    permissions=[], raw_claims={"employee_id": account.employee_id},
                    session_id=str(session_row.id), token_hash=token_hash, staff_account_id=str(account.id),
                )
            if supplier_team_token:
                permissions = account.page_permissions or {}
                if not permits_managed_supplier_request(
                    request.url.path, request.method, role=account.role, permissions=permissions,
                ):
                    raise HTTPException(status_code=403, detail="Supplier access is outside your assigned scope")
                return CurrentUser(
                    subject=account.employee_id, username=account.username, roles=["SUPPLIER"],
                    permissions=_supplier_material_permissions(permissions),
                    raw_claims={"supplier_id": str(account.supplier_organization_id), "supplier_role": account.role},
                    session_id=str(session_row.id), token_hash=token_hash, staff_account_id=str(account.id),
                )
            if head_token or account.role == "HEAD_ADMIN":
                if not head_token or account.role != "HEAD_ADMIN" or not permits_head_admin_request(request.url.path, request.method):
                    raise HTTPException(status_code=403, detail="Business administration access is restricted")
                return CurrentUser(
                    subject=account.employee_id, username=account.username, roles=["HEAD_ADMIN"],
                    permissions=[], raw_claims={"employee_id": account.employee_id},
                    session_id=str(session_row.id), token_hash=token_hash, staff_account_id=str(account.id),
                )
            if system_token:
                if (
                    account.role != "SYSTEM_ADMIN" or account.system_admin_recovery_id is None
                    or not permits_system_admin_request(request.url.path, request.method)
                ):
                    raise HTTPException(status_code=403, detail="System administration access is restricted")
                return CurrentUser(
                    subject=account.employee_id,
                    username=account.username,
                    roles=["SYSTEM_ADMIN"],
                    permissions=[],
                    raw_claims={"employee_id": account.employee_id},
                    session_id=str(session_row.id),
                    token_hash=token_hash,
                    staff_account_id=str(account.id),
                )
            role_key = account.role.strip().upper().replace(" ", "_")
            if role_key in {"SITE_MANAGER", "SITE_ENGINEER"}:
                from app.security.site_operations import permits_site_request

                if not permits_site_request(role_key, request.url.path, request.method):
                    raise HTTPException(403, "This action is outside your site role")
            role = {
                "SUPER_ADMIN": "ADMIN",
                "ADMIN_OFFICER": "ADMIN",
                "PROCUREMENT_MANAGER": "MANAGER",
                "PROCUREMENT_OFFICER": "PROCUREMENT",
                "WAREHOUSE_MANAGER": "WAREHOUSE_MANAGER",
                "WAREHOUSE_OPERATOR": "WAREHOUSE_OPERATOR",
                "SITE_MANAGER": "ASSEMBLY_MANAGER",
                "SITE_ENGINEER": "ASSEMBLY",
            }.get(role_key, role_key)

            perms = []
            if role in ("ADMIN", "WAREHOUSE_MANAGER", "WAREHOUSE"):
                perms = ["gate:read", "gate:write", "gate:approve", "gate:verify", "gate:entry:read", "gate:entry:create", "storage:read", "storage:write", "receiving:read", "receiving:write", "returns:read", "returns:write", "warehouse:read", "warehouse:write", "dispatch:read", "dispatch:write", "dispatch:execute"]
            elif role == "SUPPLIER":
                perms = _supplier_material_permissions(account.page_permissions or {})
            elif role == "WAREHOUSE_OPERATOR":
                perms = ["warehouse:read", "warehouse:write", "storage:read", "putaway:execute", "pickup:execute"]
            elif role_key == "SITE_MANAGER":
                perms = ["material_request:read", "assembly:read"]
            elif role in ("ASSEMBLY", "ASSEMBLY_MANAGER"):
                perms = ["material_request:create", "material_request:read", "assembly:read", "assembly:write"]
            elif role in ("DISPATCH", "DISPATCH_MANAGER"):
                perms = ["dispatch:read", "dispatch:write", "dispatch:execute"]

            claims = {
                "employee_id": account.employee_id,
                "account_role": account.role,
                "assembly_unit_code": account.assembly_unit_code,
                "applications": account.applications or [],
                "warehouse_ref_id": str(account.warehouse_ref_id) if account.warehouse_ref_id else None,
                "warehouse_code": account.warehouse.warehouse_code if account.warehouse else None,
                "warehouse_name": account.warehouse.warehouse_name if account.warehouse else None,
            }
            if role_key == "SITE_ENGINEER":
                from app.modules.assembly.infrastructure.persistence.models import AssemblyUnitModel, SiteEngineerUnitAssignmentModel
                async with AsyncSessionFactory() as scope_session:
                    assignments = await scope_session.scalars(
                        select(AssemblyUnitModel.unit_code)
                        .join(SiteEngineerUnitAssignmentModel, SiteEngineerUnitAssignmentModel.assembly_unit_id == AssemblyUnitModel.id)
                        .where(
                            SiteEngineerUnitAssignmentModel.site_engineer_account_id == account.id,
                            SiteEngineerUnitAssignmentModel.is_active.is_(True),
                            AssemblyUnitModel.status == "ACTIVE",
                            AssemblyUnitModel.project_id.is_not(None),
                        )
                    )
                    codes = [code.strip().upper() for code in assignments]
                    if request.url.path.startswith("/api/dispatches/"):
                        from app.modules.dispatch.infrastructure.persistence.models import DispatchModel

                        try:
                            dispatch_id = UUID(request.url.path.split("/")[3])
                        except ValueError:
                            raise HTTPException(404, "Dispatch order not found") from None
                        in_scope = await scope_session.scalar(select(DispatchModel.id).where(
                            DispatchModel.id == dispatch_id,
                            DispatchModel.dispatch_type == "SUPPLIER_FINISHED_GOODS",
                            DispatchModel.assembly_unit_code.in_(codes),
                        ))
                        if in_scope is None:
                            raise HTTPException(404, "Dispatch order not found")
                claims["assigned_assembly_unit_codes"] = codes
            return CurrentUser(
                subject=account.employee_id,
                username=account.username,
                roles=[role],
                permissions=perms,
                raw_claims=claims,
                session_id=str(session_row.id) if session_row else None,
                token_hash=token_hash,
                staff_account_id=str(account.id),
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")

    if not strict_session and settings.environment.lower() in ("local", "dev", "test", "development"):
        if token == "mock-jwt-manager-token" and settings.environment.lower() == "test":
            return CurrentUser(
                subject="manager",
                username="manager",
                roles=["MANAGER"],
                permissions=["procurement:approve", "gate:approve"],
                raw_claims={},
            )
        if token == "mock-jwt-supplier-token" and settings.environment.lower() == "test":
            return CurrentUser(
                subject="supplier",
                username="supplier_partner",
                roles=["SUPPLIER"],
                permissions=[],
                raw_claims={"supplier_id": "sup-00001"},
            )
        if settings.environment.lower() != "test":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid")
        elif token == "mock-jwt-warehouse-token":
            return CurrentUser(
                subject="warehouse_manager",
                username="warehouse_manager",
                roles=["WAREHOUSE", "ADMIN"],
                permissions=["gate:read", "gate:entry:create", "gate:entry:read", "gate:entry:verify", "gate:write", "warehouse:write"],
                raw_claims={},
            )
        elif token == "mock-jwt-gate-entry-token":
            return CurrentUser(
                subject="gate_security",
                username="gate_security",
                roles=["GATE_SECURITY"],
                permissions=["gate:read", "gate:write", "gate:verify", "gate:entry:create", "gate:entry:read", "gate:entry:verify", "dispatch:read", "dispatch:execute"],
                raw_claims={},
            )
        elif token == "mock-jwt-grn-token":
            return CurrentUser(
                subject="grn_officer",
                username="grn_officer",
                roles=["GRN", "WAREHOUSE"],
                permissions=["gate:read", "gate:entry:create", "gate:entry:read", "gate:entry:verify", "gate:write", "warehouse:write"],
                raw_claims={},
            )
        elif token == "mock-jwt-warehouse-token":
            return CurrentUser(
                subject="warehouse",
                username="warehouse",
                roles=["WAREHOUSE", "ADMIN"],
                permissions=["gate:write", "gate:entry:create", "gate:entry:read", "gate:entry:verify"],
                raw_claims={},
            )
        elif token == "mock-jwt-gate-entry-token" or token == "mock-jwt-grn-token":
            return CurrentUser(
                subject="gate_operator",
                username="gate_operator",
                roles=["GATE_OPERATOR", "ADMIN"],
                permissions=["gate:write", "gate:entry:create", "gate:entry:read", "gate:entry:verify"],
                raw_claims={},
            )
        elif token == "mock-jwt-warehouse-token":
            return CurrentUser(
                subject="warehouse",
                username="warehouse",
                roles=["WAREHOUSE"],
                permissions=[
                    "gate:read",
                    "gate:write",
                    "gate:approve",
                    "gate:verify",
                    "gate:entry:read",
                    "gate:entry:create",
                    "storage:read",
                    "storage:write",
                    "receiving:read",
                    "receiving:write",
                    "returns:read",
                    "returns:write",
                    "warehouse:read",
                    "warehouse:write",
                ],
                raw_claims={},
            )
        elif token == "mock-jwt-warehouse-token":
            return CurrentUser(
                subject="warehouse",
                username="warehouse",
                roles=["WAREHOUSE"],
                permissions=[
                    "gate:read",
                    "gate:write",
                    "gate:verify",
                    "gate:approve",
                    "receiving:read",
                ],
                raw_claims={},
            )
        elif token == "mock-jwt-gate-entry-token":
            return CurrentUser(
                subject="gate_security",
                username="gate_security",
                roles=["GATE_SECURITY"],
                permissions=["gate:read", "gate:write", "gate:verify", "receiving:read"],
                raw_claims={},
            )
        elif token == "mock-jwt-warehouse-operator-token":
            return CurrentUser(
                subject="EMP-KEEPER-001",
                username="warehouse_keeper_mech",
                roles=["WAREHOUSE_OPERATOR"],
                permissions=["warehouse:read", "storage:read", "putaway:execute", "pickup:execute"],
                raw_claims={"warehouse_code": "WH-001", "employee_id": "EMP-KEEPER-001"},
            )
        elif token == "mock-jwt-warehouse-operator-token":
            claims = {"warehouse_code": "WH-001", "employee_id": "EMP-WAREHOUSE_OPERATOR-001", "username": "warehouse_operator_elec"}
            try:
                from sqlalchemy import select, or_, func
                from sqlalchemy.orm import selectinload
                from app.database.session import AsyncSessionFactory
                from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

                async with AsyncSessionFactory() as session:
                    stmt = (
                        select(UserAccountModel)
                        .options(selectinload(UserAccountModel.warehouse))
                        .where(
                            or_(
                                UserAccountModel.employee_id == "EMP-WAREHOUSE_OPERATOR-001",
                                UserAccountModel.username == "warehouse_operator_elec",
                            )
                        )
                    )
                    res = await session.execute(stmt)
                    mgr = res.scalars().first()
                    if mgr:
                        claims["warehouse_ref_id"] = str(mgr.warehouse_ref_id)
                        claims["employee_id"] = mgr.employee_id
                        claims["full_name"] = mgr.full_name
                        if mgr.warehouse:
                            claims["warehouse_code"] = mgr.warehouse.warehouse_code
            except Exception:
                pass

            return CurrentUser(
                subject=claims.get("employee_id", "EMP-WAREHOUSE_OPERATOR-001"),
                username="warehouse_operator_elec",
                roles=["WAREHOUSE_OPERATOR"],
                permissions=["warehouse:read", "warehouse:write", "storage:read", "putaway:execute", "pickup:execute"],
                raw_claims=claims,
            )
        elif token.startswith("mock-jwt-warehouse-operator-") or token.startswith("mock-jwt-warehouse-operator-"):
            is_keeper = token.startswith("mock-jwt-warehouse-operator-")
            prefix = "mock-jwt-warehouse-operator-" if is_keeper else "mock-jwt-warehouse-operator-"
            mgr_key = token.removeprefix(prefix)
            claims = {"employee_id": mgr_key}
            role_name = "WAREHOUSE_OPERATOR" if is_keeper else "WAREHOUSE_OPERATOR"
            username = f"{role_name.lower()}_{mgr_key.lower()}"
            roles = [role_name]
            permissions = ["warehouse:read", "storage:read", "putaway:execute", "pickup:execute"]
            if not is_keeper:
                permissions.append("warehouse:write")

            try:
                from sqlalchemy import select, or_, func
                from sqlalchemy.orm import selectinload
                from app.database.session import AsyncSessionFactory
                from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

                async with AsyncSessionFactory() as session:
                    key_lower = mgr_key.strip().lower()
                    stmt = (
                        select(UserAccountModel)
                        .options(selectinload(UserAccountModel.warehouse))
                        .where(
                            or_(
                                func.lower(UserAccountModel.employee_id) == key_lower,
                                func.lower(UserAccountModel.username) == key_lower,
                                func.lower(UserAccountModel.full_name) == key_lower,
                                func.lower(UserAccountModel.email) == key_lower,
                                func.lower(UserAccountModel.username) == f"warehouse_operator_{key_lower}",
                                func.lower(UserAccountModel.username) == f"warehouse_keeper_{key_lower}",
                                func.lower(UserAccountModel.username) == f"warehouse_mgr_{key_lower}",
                            )
                        )
                        .order_by(UserAccountModel.created_at.desc())
                    )
                    res = await session.execute(stmt)
                    mgr = res.scalars().first()
                    if mgr:
                        username = mgr.username
                        claims["warehouse_ref_id"] = str(mgr.warehouse_ref_id)
                        claims["employee_id"] = mgr.employee_id
                        claims["full_name"] = mgr.full_name
                        if mgr.warehouse:
                            claims["warehouse_code"] = mgr.warehouse.warehouse_code
            except Exception:
                pass

            if "warehouse_code" not in claims:
                code_map = {"elec": "WH-001", "mech": "WH-001", "inst": "STR-003", "spare": "STR-004", "raw": "STR-005"}
                claims["warehouse_code"] = code_map.get(mgr_key.lower(), f"STR-{mgr_key.upper()}")

            return CurrentUser(
                subject=claims.get("employee_id", mgr_key),
                username=username,
                roles=roles,
                permissions=permissions,
                raw_claims=claims,
            )
        elif token in ("mock-jwt-assembly-token", "mock-jwt-assembly-manager-token"):
            return CurrentUser(
                subject="EMP-ASSEMBLY-001",
                username="assembly_manager",
                roles=["ASSEMBLY_MANAGER", "ASSEMBLY"],
                permissions=["material_request:create", "material_request:read", "assembly:read", "assembly:write"],
                raw_claims={"department": "Assembly", "employee_id": "EMP-ASSEMBLY-001"},
            )
        elif token in ("mock-jwt-dispatch-token", "mock-jwt-dispatch-manager-token"):
            return CurrentUser(
                subject="EMP-DISPATCH-001",
                username="dispatch_manager",
                roles=["DISPATCH", "DISPATCH_MANAGER", "WAREHOUSE"],
                permissions=["dispatch:read", "dispatch:write", "dispatch:execute", "gate:read"],
                raw_claims={"department": "Dispatch", "employee_id": "EMP-DISPATCH-001"},
            )

    try:
        claims = await decode_and_validate(token)
        # These account roles use persisted sessions for their request scope.
        from sqlalchemy import func, or_, select
        from app.database.session import AsyncSessionFactory
        from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

        identities = {
            value.strip().lower() for key in ("sub", "username", "employee_id")
            if isinstance(value := claims.get(key), str) and value.strip()
        }
        account_ids = []
        for identity in identities:
            try:
                account_ids.append(UUID(identity))
            except ValueError:
                continue
        if identities:
            async with AsyncSessionFactory() as session:
                scoped_role = await session.scalar(select(UserAccountModel.role).where(
                    UserAccountModel.role.in_(("SYSTEM_ADMIN", "SITE_MANAGER", "SITE_ENGINEER", "SAFETY_ENGINEER")),
                    or_(
                        UserAccountModel.id.in_(account_ids),
                        func.lower(UserAccountModel.username).in_(identities),
                        func.lower(UserAccountModel.employee_id).in_(identities),
                    ),
                ).limit(1))
            if scoped_role is not None:
                raise HTTPException(status_code=401, detail="Sign in again with your staff account")
        user = CurrentUser(
            subject=claims.get("sub", ""),
            username=claims.get("username", claims.get("sub", "")),
            roles=claims.get("roles", []),
            permissions=claims.get("permissions", []),
            raw_claims=claims,
        )
        if not strict_session and roles_hdr and is_test_bypass_enabled(settings):
            roles = [r.strip() for r in roles_hdr.split(",") if r.strip()]
            user_name = request.headers.get("X-User-Name") or request.headers.get("x-user-name") or request.headers.get("X-User-Username") or request.headers.get("x-user-username") or user.username
            user_id = request.headers.get("X-User-Id") or request.headers.get("x-user-id") or request.headers.get("X-User-Subject") or request.headers.get("x-user-subject") or user.subject
            warehouse_code = request.headers.get("X-Warehouse-Code") or request.headers.get("x-warehouse-code") or request.headers.get("X-User-Warehouse-Code") or request.headers.get("x-user-warehouse-code")
            warehouse_ref_id = request.headers.get("X-Warehouse-Id") or request.headers.get("x-warehouse-id") or request.headers.get("X-User-Warehouse-Id") or request.headers.get("x-user-warehouse-id")
            emp_id = request.headers.get("X-Employee-Id") or request.headers.get("x-employee-id") or request.headers.get("X-User-Employee-Id") or request.headers.get("x-user-employee-id") or user.subject
            claims_override = dict(claims)
            if warehouse_code:
                claims_override["warehouse_code"] = warehouse_code
            if warehouse_ref_id:
                claims_override["warehouse_ref_id"] = warehouse_ref_id
            if emp_id:
                claims_override["employee_id"] = emp_id
            roles_upper = {r.upper() for r in roles}
            perms = list(user.permissions)
            if "WAREHOUSE" in roles_upper or "WAREHOUSE_MANAGER" in roles_upper:
                perms.extend(["gate:read", "gate:write", "gate:approve", "gate:verify", "gate:entry:read", "gate:entry:create", "storage:read", "storage:write", "receiving:read", "receiving:write", "returns:read", "returns:write", "warehouse:read", "warehouse:write", "material:read", "material:write"])
            if "GATE_SECURITY" in roles_upper:
                perms.extend(["gate:read", "gate:write", "gate:entry:read", "gate:entry:create", "gate:entry:verify"])
            if "WAREHOUSE_OPERATOR" in roles_upper:
                perms.extend(["warehouse:read", "warehouse:write", "storage:read", "putaway:execute", "pickup:execute"])
            if "WAREHOUSE_OPERATOR" in roles_upper:
                perms.extend(["warehouse:read", "storage:read", "putaway:execute", "pickup:execute"])
            if "ASSEMBLY" in roles_upper:
                perms.extend(["material_request:create", "material_request:read"])
            user = CurrentUser(
                subject=user_id,
                username=user_name,
                roles=roles,
                permissions=list(dict.fromkeys(perms)),
                raw_claims=claims_override,
            )
        return user
    except Exception as exc:
        if isinstance(exc, TokenValidationError):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid",
        ) from exc


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> CurrentUser:
    """Resolve the request user and expose it to request-scoped middleware."""
    user = await _resolve_current_user(request, credentials)
    request.state.audit_user = user
    if user.staff_account_id is None or user.roles not in (["SYSTEM_ADMIN"], ["HEAD_ADMIN"], ["SAFETY_ENGINEER"]):
        reject_reserved_roles(user.roles)
    return user


async def get_verified_document_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> CurrentUser:
    user = await _resolve_current_user(request, credentials, strict_session=True)
    request.state.audit_user = user
    reject_reserved_roles(user.roles)
    return user


def reject_reserved_roles(roles: list[str]) -> None:
    if any(is_reserved_administrative_role(role) or role.strip().upper().replace("-", "_").replace(" ", "_") == "SAFETY_ENGINEER" for role in roles):
        raise HTTPException(status_code=403, detail="This account role is not enabled")


def require_permission(*permissions: str):
    async def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        user_roles = {r.strip().upper() for r in user.roles}
        if (
            "ADMIN" in user_roles
            or "WAREHOUSE" in user_roles
            or "WAREHOUSE_MANAGER" in user_roles
            or "PROCUREMENT" in user_roles
            or "PROCUREMENT_OFFICER" in user_roles
            or "GRN" in user_roles
            or "GRN_MANAGER" in user_roles
            or "DISPATCH" in user_roles
            or "DISPATCH_MANAGER" in user_roles
        ):
            return user
        if "GATE_SECURITY" in user_roles and any(
            permission in {"gate:read", "gate:write", "gate:verify", "gate:entry:read", "gate:entry:create", "gate:entry:verify"}
            for permission in permissions
        ):
            return user
        if any(p in user.permissions for p in permissions):
            return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required permission: {', '.join(permissions)}",
        )

    return _checker

