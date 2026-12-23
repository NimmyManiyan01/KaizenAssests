"""HTTP boundary for database-backed supplier team credentials."""

import re

from app.security.administrative_policy import SUPPLIER_PERMISSION_CEILING

MANAGED_SUPPLIER_TOKEN_PREFIX = "supplier-team-db-"
TEAM_API = "/api/v1/supplier-team"
MATERIAL_PACKAGE_API = "/api/v1/material-packages"
_READ = {"GET", "HEAD"}
_SESSION_ACTIONS = {
    ("POST", "/api/v1/auth/logout"), ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/change-password"), ("GET", "/api/v1/auth/sessions"),
    ("POST", "/api/v1/auth/logout-all"), ("POST", "/api/v1/auth/logout-others"),
}


def permits_managed_supplier_request(path: str, method: str, *, role: str, permissions: dict) -> bool:
    path = path.rstrip("/")
    if (method, path) in _SESSION_ACTIONS or (method in _READ and path == f"{TEAM_API}/profile"):
        return True
    if path == TEAM_API or path.startswith(TEAM_API + "/"):
        return role == "SUPPLIER_ADMIN"
    if path.startswith("/api/v1/hse/"):
        # Supplier Admins follow every work permit on site, read-only.
        from app.security.site_operations import permits_work_permit_request

        return role == "SUPPLIER_ADMIN" and method in _READ and permits_work_permit_request(path, method)

    def granted(page: str) -> bool:
        access = permissions.get(page)
        ceiling = SUPPLIER_PERMISSION_CEILING.get(page)
        return bool(ceiling) and (
            access in {"READ", "WRITE"} if method in _READ else access == ceiling == "WRITE"
        )

    if path == MATERIAL_PACKAGE_API or path.startswith(MATERIAL_PACKAGE_API + "/"):
        if (method, path) == ("POST", MATERIAL_PACKAGE_API + "/lookup"):
            return permissions.get("/supplier-materials") in {"READ", "WRITE"}
        return granted("/supplier-materials")

    if path == "/api/gate/expected-deliveries" and method in _READ:
        return granted("/supplier-dashboard") or granted("/supplier/asns")
    if (
        path == "/api/gate/materials" and method in _READ | {"POST"}
        or re.fullmatch(r"/api/gate/materials/[^/]+", path) and method in {"PUT", "DELETE"}
        or re.fullmatch(r"/api/gate/materials/[^/]+/status", path) and method == "PATCH"
    ):
        return granted("/supplier-materials") or (method in _READ and granted("/supplier/asns"))
    if (
        method in _READ and (path in {"/api/gate/supplier/warehouses", "/api/gate/asns/next-number"}
                             or re.fullmatch(r"/api/gate/asn/[^/]+|/api/gate/asns/[^/]+/(?:pdf|documents(?:/[^/]+/content)?)", path))
        or method == "POST" and (path == "/api/gate/asns" or re.fullmatch(r"/api/gate/asns/[^/]+/(revise|dispatch|cancel)", path))
        or method in {"PUT", "DELETE"} and re.fullmatch(r"/api/gate/asns/[^/]+", path)
    ):
        return granted("/supplier/asns")
    if (
        method in _READ and (path == "/api/damage-claims" or re.fullmatch(r"/api/damage-claims/[^/]+", path))
        or method == "POST" and re.fullmatch(r"/api/damage-claims/[^/]+/(respond|replacement-shipments|returns)", path)
    ):
        return granted("/damage-claims")
    if (
        path == "/api/v1/assembly/supplier/finished-goods-dispatch-requests" and method in _READ | {"POST"}
        or path == "/api/v1/assembly/supplier/pickup-finished-goods" and method in _READ
    ):
        return granted("/supplier/dispatch")
    if method in _READ and path in {f"/api/v1/reports/{item}" for item in ("catalog", "summary", "records", "export", "detail")}:
        return granted("/reports")
    return False
