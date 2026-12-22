"""
Global authentication enforcement middleware for Kaizen AMS Business Service (CHG-SEC-005).
Intercepts all HTTP requests and enforces authentication on non-whitelisted routes,
closing the unauthenticated API attack surface (VAL-SEC-006).
"""
from __future__ import annotations

import json
import re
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

# Exact whitelisted routes that require zero authentication. Every other route needs a
# verified, active session. The /api entries are pinned by
# tests/test_api_authentication_coverage.py, so a change here must be made there too.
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
    # Authenticated by its HMAC signature, not by a session
    "/webhooks/events",
    "/api/v1/assistant/chat/anonymous",
    # Sign-in and session renewal: the caller has no valid access token yet
    "/api/v1/auth/login",
    "/api/v1/auth/dev-login",
    "/api/v1/auth/supplier-login",
    "/api/v1/auth/refresh",
    # Verifies the old password itself
    "/api/v1/auth/change-password",
    # The emailed one-time token is the credential
    "/api/v1/auth/magic-login",
    "/api/v1/auth/verify-magic-token",
}

PUBLIC_OIDC_ROUTE = re.compile(r"/api/v1/auth/oidc/[^/]+/(?:start|callback)")

# Prefix whitelisted routes (static media, short-links)
PUBLIC_PREFIX_ROUTES: Tuple[str, ...] = (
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

    if PUBLIC_OIDC_ROUTE.fullmatch(clean_path):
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


async def _reject_unverified_session(
    scope: Scope, receive: Receive, headers: Headers, token: str,
) -> JSONResponse | None:
    """Return the response to send when the token has no verified, active session."""
    try:
        await get_current_user(
            Request(scope, receive), HTTPAuthorizationCredentials(scheme="Bearer", credentials=token),
        )
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=_cors_headers(headers))
    return None


class AuthenticationEnforcementMiddleware:
    """
    ASGI middleware ensuring that any request targeting non-public routes
    must present valid authentication credentials (Bearer token or test bypass header).

    The token is resolved to an active session here, so a route that forgets its own
    user dependency is still closed. Route dependencies continue to decide what the
    user may do.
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
        session_verified = False
        if auth_hdr.lower().startswith("bearer ") and auth_hdr[7:].strip().startswith(MANAGED_SUPPLIER_TOKEN_PREFIX):
            # Checked on public routes too: managed suppliers have a request scope.
            rejection = await _reject_unverified_session(scope, receive, headers, auth_hdr[7:].strip())
            if rejection is not None:
                await rejection(scope, receive, send)
                return
            session_verified = True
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

        # 1. Authorization: Bearer <token> must resolve to a verified, active session
        if auth_hdr.lower().startswith("bearer "):
            if not session_verified:
                rejection = await _reject_unverified_session(scope, receive, headers, auth_hdr[7:].strip())
                if rejection is not None:
                    await rejection(scope, receive, send)
                    return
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

