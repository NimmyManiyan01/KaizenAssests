"""The routes available to dedicated administrative credentials."""

import re

from app.security.supplier_scope import MATERIAL_PACKAGE_API

SYSTEM_ADMIN_TOKEN_PREFIX = "system-admin-db-"
SYSTEM_ADMIN_API = "/api/v1/system-admin"
HEAD_ADMIN_TOKEN_PREFIX = "head-admin-db-"
SAFETY_ENGINEER_TOKEN_PREFIX = "safety-engineer-db-"
HSE_API = "/api/v1/hse"


def is_hse_path(path: str) -> bool:
    return path == HSE_API or path.startswith(HSE_API + "/")


def permits_safety_engineer_request(path: str, method: str) -> bool:
    return is_hse_path(path) or (method, path.rstrip("/")) in {
        ("POST", "/api/v1/auth/logout"), ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/change-password"), ("GET", "/api/v1/auth/sessions"),
        ("POST", "/api/v1/auth/logout-all"), ("POST", "/api/v1/auth/logout-others"),
    }


def permits_head_admin_request(path: str, method: str) -> bool:
    path = path.rstrip("/")
    if is_hse_path(path):
        # Equipment categories are the only HSE data a Head Admin maintains.
        return (method in {"GET", "HEAD"} or (method, path) == ("POST", HSE_API + "/equipment-categories")
                or method in {"PATCH", "DELETE"} and re.fullmatch(HSE_API + r"/equipment-categories/[0-9a-fA-F-]{36}", path) is not None)
    if method in {"GET", "HEAD"} and (
        path == "/api/v1/assembly/receipt-inspections/exceptions"
        or re.fullmatch(r"/api/v1/assembly/material-requests/[^/]+/receipt-inspection(?:/[^/]+/evidence/[0-9]+)?", path)
    ):
        return True
    if path == MATERIAL_PACKAGE_API or path.startswith(MATERIAL_PACKAGE_API + "/"):
        return method in {"GET", "HEAD"} or (method, path) == ("POST", MATERIAL_PACKAGE_API + "/lookup")
    if path.startswith("/api/v1/reports/"):
        return method in {"GET", "HEAD"} and path.removeprefix("/api/v1/reports/") in {
            "catalog", "summary", "records", "detail", "export", "journeys",
        }
    if path.startswith("/api/v1/admin/"):
        if method in {"GET", "HEAD"}:
            return path.removeprefix("/api/v1/admin/") in {
                "overview", "roles", "users", "assembly-units", "supplier-primary",
                "site-hierarchy/projects", "site-hierarchy/units", "site-hierarchy/engineers",
                "site-hierarchy/my-workspace",
            }
        return (
            (method, path) in {("POST", "/api/v1/admin/users"), ("POST", "/api/v1/admin/supplier-primary")}
            or method == "PATCH" and (path.startswith("/api/v1/admin/users/") or path == "/api/v1/admin/supplier-primary")
        )
    return (method, path) in {
        ("POST", "/api/v1/auth/logout"), ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/change-password"), ("GET", "/api/v1/auth/sessions"),
        ("POST", "/api/v1/auth/logout-all"), ("POST", "/api/v1/auth/logout-others"),
    }


def permits_system_admin_request(path: str, method: str) -> bool:
    return path.startswith(SYSTEM_ADMIN_API + "/") or (method, path) in {
        ("POST", "/api/v1/auth/logout"),
        ("PATCH", "/api/v1/admin/supplier-primary"),
    }
