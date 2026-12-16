"""
Global authentication enforcement middleware for Kaizen AMS Business Service (CHG-SEC-005).
Intercepts all HTTP requests and enforces authentication on non-whitelisted routes,
closing the unauthenticated API attack surface (VAL-SEC-006).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Set, Tuple

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.requests import Request
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config.settings import get_settings
from app.logging.logger import get_logger
from app.security.dependencies import get_current_user, is_test_bypass_enabled
from app.security.supplier_scope import MANAGED_SUPPLIER_TOKEN_PREFIX
from app.security.system_admin_scope import (
    HEAD_ADMIN_TOKEN_PREFIX, SYSTEM_ADMIN_TOKEN_PREFIX, permits_head_admin_request, permits_system_admin_request,
    SAFETY_ENGINEER_TOKEN_PREFIX, permits_safety_engineer_request,
)

logger = get_logger(__name__)

# Exact whitelisted routes that require zero authentication
PUBLIC_EXACT_ROUTES: Set[str] = {
    "/",
    "/health",
    "/health/live",
    "/health/ready",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
    "/api/v1/notifications/webhook",
    "/api/v1/assistant/chat/anonymous",
    "/api/debug-assembly",
}

# Prefix whitelisted routes (authentication life-cycle, static media, short-links)
PUBLIC_PREFIX_ROUTES: Tuple[str, ...] = (
    "/api/v1/auth/",
    "/media",
    "/static",
    "/q/",
    "/po/",
)


def is_public_route(path: str) -> bool:
    """Check if the requested path is explicitly exempted from authentication."""
    # Normalize trailing slash for exact matches (except root)
    clean_path = path.rstrip("/") if len(path) > 1 else path

    if clean_path in PUBLIC_EXACT_ROUTES or path in PUBLIC_EXACT_ROUTES:
        return True

    for prefix in PUBLIC_PREFIX_ROUTES:
        if path.startswith(prefix):
            return True

    return False


def _cors_headers(headers: Headers) -> dict[str, str]:
    """Echo allowed CORS origin on 401 responses to prevent browser opaque blocking."""
    origin = headers.get("origin")
    allowed_origins = get_settings().cors_allow_origins
    is_allowed = (
        bool(origin)
        and (
            origin in allowed_origins
            or "*" in allowed_origins
            or origin.endswith(".azurecontainerapps.io")
            or "localhost" in origin
            or "127.0.0.1" in origin
        )
    )
    if not is_allowed:
        return {}
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Credentials": "true",
        "Vary": "Origin",
    }


class AuthenticationEnforcementMiddleware:
    """
    ASGI middleware ensuring that any request targeting non-public routes
    must present valid authentication credentials (Bearer token or test bypass header).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        # CORS preflight requests must never be rejected by auth middleware
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        headers = Headers(scope=scope)
        auth_hdr = headers.get("authorization", "").strip()
        if (auth_hdr.lower().startswith("bearer ")
                and auth_hdr[7:].strip().startswith(SAFETY_ENGINEER_TOKEN_PREFIX)
                and not permits_safety_engineer_request(path, method)):
            await JSONResponse(
                {"detail": "Safety Engineer access is restricted to HSE"}, status_code=403,
                headers=_cors_headers(headers),
            )(scope, receive, send)
            return
        if auth_hdr.lower().startswith("bearer ") and auth_hdr[7:].strip().startswith(MANAGED_SUPPLIER_TOKEN_PREFIX):
            try:
                await get_current_user(Request(scope, receive), HTTPAuthorizationCredentials(
                    scheme="Bearer", credentials=auth_hdr[7:].strip(),
                ))
            except HTTPException as exc:
                await JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=_cors_headers(headers))(
                    scope, receive, send,
                )
                return
        if (
            auth_hdr.lower().startswith("bearer ")
            and auth_hdr[7:].strip().startswith(HEAD_ADMIN_TOKEN_PREFIX)
            and not permits_head_admin_request(path, method)
        ):
            await JSONResponse(
                {"detail": "Business administration access is restricted"}, status_code=403,
                headers=_cors_headers(headers),
            )(scope, receive, send)
            return
        if (
            auth_hdr.lower().startswith("bearer ")
            and SYSTEM_ADMIN_TOKEN_PREFIX in auth_hdr[7:].strip()
            and not permits_system_admin_request(path, method)
        ):
            await JSONResponse(
                {"detail": "System administration access is restricted"},
                status_code=403,
                headers=_cors_headers(headers),
            )(scope, receive, send)
            return
        if is_public_route(path):
            await self.app(scope, receive, send)
            return

        settings = get_settings()

        # 1. Check for standard Authorization: Bearer <token>
        auth_hdr = headers.get("authorization") or headers.get("Authorization")
        if auth_hdr and auth_hdr.strip().lower().startswith("bearer ") and len(auth_hdr.strip()) > 7:
            await self.app(scope, receive, send)
            return

        # 2. Check for permitted test bypass headers if explicitly enabled
        if is_test_bypass_enabled(settings):
            roles_hdr = headers.get("x-user-roles") or headers.get("x-user-role")
            if roles_hdr and roles_hdr.strip():
                await self.app(scope, receive, send)
                return

        # 3. Reject unauthenticated request with standard 401
        logger.warning(
            "AuthenticationEnforcementMiddleware: Rejected unauthenticated request to %s %s from client %s",
            method,
            path,
            scope.get("client"),
        )
        response = JSONResponse(
            status_code=401,
            content={
                "detail": "Missing bearer token or authentication credentials",
                "message": "Authentication required for this resource",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            headers=_cors_headers(headers),
        )
        await response(scope, receive, send)

