"""Authorization rules for future delegated account workflows."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class AdministrativeRole(StrEnum):
    SYSTEM_ADMIN = "SYSTEM_ADMIN"
    HEAD_ADMIN = "HEAD_ADMIN"
    SUPPLIER_ADMIN = "SUPPLIER_ADMIN"
    SUPPLIER_USER = "SUPPLIER_USER"


class AccountAction(StrEnum):
    VIEW = "VIEW"
    CREATE = "CREATE"
    MANAGE = "MANAGE"
    ASSIGN_ROLE = "ASSIGN_ROLE"
    GRANT_PERMISSIONS = "GRANT_PERMISSIONS"
    UPDATE_STATUS = "UPDATE_STATUS"
    DEACTIVATE = "DEACTIVATE"
    REVOKE_ACCESS = "REVOKE_ACCESS"


OPERATIONAL_ROLES = frozenset({"WAREHOUSE_MANAGER", "GATE_SECURITY", "GRN", "QUALITY", "ASSEMBLY_MANAGER", "DISPATCH", "SITE_MANAGER", "SITE_ENGINEER"})
HEAD_ADMIN_MANAGED_STAFF_ROLES = OPERATIONAL_ROLES | {"SAFETY_ENGINEER"}
HEAD_ADMIN_ASSIGNABLE_ROLES = frozenset({"WAREHOUSE_MANAGER", "GATE_SECURITY", "GRN", "SITE_MANAGER", "SAFETY_ENGINEER"})
LEGACY_PRIVILEGED_ROLES = frozenset({"ADMIN", "SUPER_ADMIN", "SUPERUSER", "ADMIN_OFFICER"})
SUPPLIER_ROLES = frozenset({AdministrativeRole.SUPPLIER_ADMIN, AdministrativeRole.SUPPLIER_USER})
SUPPLIER_PERMISSION_PAGES = frozenset({
    "/supplier-dashboard", "/supplier-materials", "/supplier/asns",
    "/damage-claims", "/supplier/dispatch", "/reports",
})
SUPPLIER_PERMISSION_CEILING = {
    page: "READ" if page in {"/supplier-dashboard", "/reports"} else "WRITE"
    for page in SUPPLIER_PERMISSION_PAGES
}


def is_reserved_administrative_role(role: str) -> bool:
    """Recognize spelling variants for rejection, never to confer authority."""
    key = "_".join(role.strip().upper().replace("-", " ").split())
    return key in AdministrativeRole.__members__


@dataclass(frozen=True)
class AccountScope:
    id: str | None
    role: str
    supplier_id: str | None = None
    active: bool = True


def _can_manage(actor: AccountScope, target: AccountScope) -> bool:
    if actor.role == AdministrativeRole.SYSTEM_ADMIN:
        return target.role == AdministrativeRole.HEAD_ADMIN and target.supplier_id is None
    if actor.role == AdministrativeRole.HEAD_ADMIN:
        return (
            target.role in HEAD_ADMIN_MANAGED_STAFF_ROLES and target.supplier_id is None
            or target.role == AdministrativeRole.SUPPLIER_ADMIN and bool(target.supplier_id)
        )
    return (
        actor.role == AdministrativeRole.SUPPLIER_ADMIN
        and target.role == AdministrativeRole.SUPPLIER_USER
        and actor.supplier_id == target.supplier_id
    )


def _can_grant(
    actor: AccountScope,
    target: AccountScope,
    requested: Mapping[str, str],
    approved: Mapping[str, str],
) -> bool:
    if target.role == "SAFETY_ENGINEER":
        return not requested
    for page, access in requested.items():
        ceiling = approved.get(page)
        if ceiling not in {"READ", "WRITE"} or access not in {"READ", "WRITE"}:
            return False
        if access == "WRITE" and ceiling != "WRITE":
            return False
        if target.role in SUPPLIER_ROLES and page not in SUPPLIER_PERMISSION_PAGES:
            return False
        if actor.role == AdministrativeRole.HEAD_ADMIN and page.lower().startswith("/admin"):
            return False
    return True


def may_administer_account(
    actor: AccountScope,
    target: AccountScope,
    action: AccountAction,
    *,
    new_role: str | None = None,
    requested_permissions: Mapping[str, str] | None = None,
    approved_permissions: Mapping[str, str] | None = None,
    primary_supplier_admin_available: bool = False,
) -> bool:
    """Evaluate server-resolved identities and server-approved page grants.

    For CREATE, target describes a proposed identity after resolving its organization.
    Callers must supply any grants bundled with account creation and enforce primary
    supplier ownership in the same transaction as provisioning.
    The approved permission ceiling must come from trusted policy for this actor and target.
    """
    if not actor.id or not actor.active or actor.role not in AdministrativeRole.__members__:
        return False
    if bool(actor.supplier_id) != (actor.role in SUPPLIER_ROLES):
        return False
    if actor.role == AdministrativeRole.SUPPLIER_USER:
        return False
    if new_role is not None and action != AccountAction.ASSIGN_ROLE:
        return False
    if requested_permissions is not None and action not in {AccountAction.CREATE, AccountAction.GRANT_PERMISSIONS}:
        return False
    if action == AccountAction.VIEW:
        if not target.id:
            return False
        return (
            actor.role == AdministrativeRole.SYSTEM_ADMIN
            or _can_manage(actor, target)
            or actor.role == AdministrativeRole.HEAD_ADMIN
            and target.role == AdministrativeRole.SUPPLIER_USER and bool(target.supplier_id)
        )
    if actor.id == target.id:
        return False
    if target.id is None and target.role == AdministrativeRole.SUPPLIER_ADMIN and not primary_supplier_admin_available:
        return False
    if action == AccountAction.CREATE:
        return target.id is None and _can_manage(actor, target) and (
            requested_permissions is None
            or approved_permissions is not None and _can_grant(actor, target, requested_permissions, approved_permissions)
        )
    if action == AccountAction.GRANT_PERMISSIONS:
        can_grant = _can_manage(actor, target) or (
            bool(target.id) and actor.role == target.role == AdministrativeRole.SYSTEM_ADMIN
            and target.supplier_id is None
        )
        return (
            can_grant and requested_permissions is not None and approved_permissions is not None
            and _can_grant(actor, target, requested_permissions, approved_permissions)
        )
    if actor.role == AdministrativeRole.SYSTEM_ADMIN and target.role == AdministrativeRole.SUPPLIER_ADMIN:
        return bool(target.id and target.supplier_id) and action in {
            AccountAction.MANAGE, AccountAction.UPDATE_STATUS, AccountAction.DEACTIVATE, AccountAction.REVOKE_ACCESS,
        }
    if not target.id or not _can_manage(actor, target):
        return False
    if action == AccountAction.ASSIGN_ROLE:
        return actor.role == AdministrativeRole.HEAD_ADMIN and (
            target.role in OPERATIONAL_ROLES and new_role in HEAD_ADMIN_ASSIGNABLE_ROLES and new_role != "SAFETY_ENGINEER"
        )
    return action in {
        AccountAction.MANAGE, AccountAction.UPDATE_STATUS,
        AccountAction.DEACTIVATE, AccountAction.REVOKE_ACCESS,
    }
