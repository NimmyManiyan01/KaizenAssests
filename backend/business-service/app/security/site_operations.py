"""Request boundaries for project administration and assigned assembly work."""

import re


ASSEMBLY_API = "/api/v1/assembly"
HSE_API = "/api/v1/hse"
HIERARCHY_API = "/api/v1/admin/site-hierarchy"
SAFE_METHODS = {"GET", "HEAD"}
AUTH_WRITES = {"change-password", "logout", "logout-all", "logout-others", "refresh"}

ENGINEER_ASSEMBLY_WRITES = (
    r"/material-requests",
    r"/material-requests/[^/]+/confirm-receipt",
    r"/orders/[^/]+/(?:start-production|complete-production|material-consumption)",
    r"/quality/inspect",
    r"/finished-goods/[^/]+/verify-qr",
    r"/supplier/finished-goods-dispatch-requests/[^/]+/allocate-fifo",
    r"/dispatch/[^/]+/scan-finished-goods",
    r"/fg-loading/[^/]+/confirm",
)
ENGINEER_DISPATCH_OPERATIONS = {
    "picking", "pick-items", "pack", "pack-items", "loading/start",
    "loading/scan-package", "loading/verify", "verify",
}


def permits_work_permit_request(path: str, method: str) -> bool:
    """Work permit routes for site and supplier sessions. The HSE router decides who may do what."""
    if method in SAFE_METHODS:
        return path in {HSE_API + "/templates", HSE_API + "/master-data"} or re.fullmatch(
            HSE_API + r"/permits(?:/actioners|/[0-9a-fA-F-]{36}(?:/attachment|/images/[0-9a-fA-F-]{36})?)?", path,
        ) is not None
    return (method == "POST" and re.fullmatch(HSE_API + r"/permits(?:/[0-9a-fA-F-]{36}/transition)?", path) is not None
            or method == "PATCH" and re.fullmatch(HSE_API + r"/permits/[0-9a-fA-F-]{36}", path) is not None)


def permits_site_request(role: str, path: str, method: str) -> bool:
    path = path.rstrip("/")
    if path == "/api/v1/hse/assigned-actions" and method in SAFE_METHODS:
        return True
    if permits_work_permit_request(path, method):
        return True
    if method == "POST" and re.fullmatch(r"/api/v1/hse/assigned-actions/[0-9a-fA-F-]{36}/evidence", path):
        return True
    if path.startswith("/api/v1/auth/"):
        action = path.removeprefix("/api/v1/auth/")
        return (method in SAFE_METHODS and action == "sessions") or (
            method == "POST" and action in AUTH_WRITES
        )
    if role == "SITE_MANAGER":
        if method in SAFE_METHODS:
            return (
                path.startswith(ASSEMBLY_API + "/")
                or path == "/api/v1/notifications"
                or path.startswith("/api/v1/reports/")
                or path in {HIERARCHY_API + "/" + name for name in ("projects", "units", "engineers")}
                or re.fullmatch(r"/api/dispatches/[0-9a-fA-F-]{36}", path) is not None
            )
        return (method == "POST" and re.fullmatch(
            HIERARCHY_API + r"/(?:projects(?:/[^/]+/units)?|engineers)", path
        ) is not None) or (method == "PATCH" and re.fullmatch(
            HIERARCHY_API + r"/(?:projects|units|engineers)/[^/]+", path
        ) is not None)

    if path.startswith(ASSEMBLY_API + "/"):
        relative = path.removeprefix(ASSEMBLY_API)
        if method in SAFE_METHODS:
            # These reads use the assembly order or request scope, or return
            # shared product and stock references needed for requisitions.
            return re.fullmatch(
                r"/(?:dashboard|products(?:/[^/]+/bom)?|available-materials|package-components|"
                r"material-requests(?:/(?!picking-tasks$)[^/]+(?:/receipt-inspection(?:/[^/]+/evidence/[0-9]+)?)?)?|production/orders|"
                r"orders/[^/]+/material-consumption(?:/verify)?|"
                r"quality/inspections(?:/[^/]+/checklist)?|"
                r"finished-goods(?:/.+)?|supplier/finished-goods-dispatch-requests|fg-loading)",
                relative,
            ) is not None
        return method == "POST" and any(re.fullmatch(pattern, relative) for pattern in ENGINEER_ASSEMBLY_WRITES)
    if path.startswith("/api/dispatches/"):
        match = re.fullmatch(r"/api/dispatches/[0-9a-fA-F-]{36}(?:/(.+))?", path)
        return bool(match and (
            method in SAFE_METHODS and match[1] is None
            or method == "POST" and match[1] in ENGINEER_DISPATCH_OPERATIONS
        ))
    return method in SAFE_METHODS and (
        path == HIERARCHY_API + "/my-workspace"
        or path in {"/api/v1/reports/" + name for name in ("catalog", "summary", "records", "detail", "export")}
    )
