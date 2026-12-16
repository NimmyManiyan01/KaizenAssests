"""Provider configuration and verification for staff OIDC sign-in."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from jose import jwt
from jose.exceptions import JOSEError

from app.config.settings import Settings

ProviderName = Literal["google", "microsoft"]
STATE_COOKIE = "wms_oidc_state"
STATE_LIFETIME_SECONDS = 600


@dataclass(frozen=True)
class OIDCProvider:
    name: ProviderName
    issuer: str
    authorize_url: str
    token_url: str
    jwks_url: str
    client_id: str
    client_secret: str


def provider_config(name: ProviderName, settings: Settings) -> OIDCProvider:
    if name == "google":
        provider = OIDCProvider(
            name, "https://accounts.google.com", "https://accounts.google.com/o/oauth2/v2/auth",
            "https://oauth2.googleapis.com/token", "https://www.googleapis.com/oauth2/v3/certs",
            settings.oidc_google_client_id, settings.oidc_google_client_secret.get_secret_value(),
        )
    else:
        try:
            tenant = str(UUID(settings.oidc_microsoft_tenant_id))
        except ValueError:
            raise HTTPException(status_code=404, detail="Microsoft sign-in is not configured") from None
        base = f"https://login.microsoftonline.com/{tenant}"
        provider = OIDCProvider(
            name, f"{base}/v2.0", f"{base}/oauth2/v2.0/authorize", f"{base}/oauth2/v2.0/token",
            f"{base}/discovery/v2.0/keys", settings.oidc_microsoft_client_id,
            settings.oidc_microsoft_client_secret.get_secret_value(),
        )
    if not provider.client_id or not provider.client_secret:
        raise HTTPException(status_code=404, detail="This sign-in provider is not configured")
    return provider


def callback_url(settings: Settings, name: ProviderName) -> str:
    base = settings.oidc_callback_base_url.rstrip("/")
    parsed = urlsplit(base)
    loopback_test = (
        not settings.is_production_like and parsed.scheme == "http"
        and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    )
    if (
        not parsed.hostname or parsed.username is not None or parsed.password is not None
        or parsed.path or parsed.query or parsed.fragment
        or (parsed.scheme != "https" and not loopback_test)
    ):
        raise HTTPException(status_code=503, detail="OIDC callback URL is not configured")
    return f"{base}/api/v1/auth/oidc/{name}/callback"


def state_cipher(settings: Settings) -> Fernet:
    try:
        return Fernet(settings.oidc_state_key.get_secret_value().encode())
    except ValueError:
        raise HTTPException(status_code=503, detail="OIDC state protection is not configured") from None


def begin_sign_in(provider: OIDCProvider, callback: str, cipher: Fernet) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urlencode({
        "client_id": provider.client_id, "response_type": "code", "scope": "openid",
        "redirect_uri": callback, "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    cookie = cipher.encrypt(json.dumps({
        "provider": provider.name, "state": state, "nonce": nonce, "verifier": verifier,
    }).encode()).decode()
    return f"{provider.authorize_url}?{query}", cookie


def validate_state(provider: OIDCProvider, cipher: Fernet, cookie: str | None, state: str) -> dict:
    try:
        payload = json.loads(cipher.decrypt((cookie or "").encode(), ttl=STATE_LIFETIME_SECONDS))
        if payload["provider"] == provider.name and hmac.compare_digest(payload["state"], state):
            return payload
    except (InvalidToken, ValueError, KeyError, TypeError):
        pass
    raise HTTPException(status_code=400, detail="Invalid or expired sign-in attempt")


async def verified_subject(provider: OIDCProvider, callback: str, code: str, state: dict) -> str:
    try:
        async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
            exchange = await client.post(provider.token_url, data={
                "grant_type": "authorization_code", "client_id": provider.client_id,
                "client_secret": provider.client_secret, "redirect_uri": callback,
                "code": code, "code_verifier": state["verifier"],
            })
            exchange.raise_for_status()
            token = exchange.json()["id_token"]
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not header.get("kid"):
                raise ValueError("Unexpected signing header")
            keys = await client.get(provider.jwks_url)
            keys.raise_for_status()
            key = next(key for key in keys.json()["keys"] if key.get("kid") == header["kid"])
            claims = jwt.decode(
                token, key, algorithms=["RS256"], audience=provider.client_id, issuer=provider.issuer,
                options={"require_exp": True, "require_iat": True, "require_sub": True, "require_aud": True},
            )
        audience = claims["aud"]
        if (
            (isinstance(audience, list) and len(audience) != 1)
            or claims.get("azp", provider.client_id) != provider.client_id
            or not hmac.compare_digest(claims.get("nonce", ""), state["nonce"])
            or not claims["sub"]
            or not isinstance(claims["iat"], int)
            or abs(time.time() - claims["iat"]) > STATE_LIFETIME_SECONDS
        ):
            raise ValueError("Unexpected identity claims")
        return claims["sub"]
    except (httpx.HTTPError, JOSEError, KeyError, TypeError, ValueError, StopIteration):
        raise HTTPException(status_code=401, detail="Could not verify the provider sign-in") from None
