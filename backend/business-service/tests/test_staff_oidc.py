import base64
import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from jose import jwt

from app.config.settings import Settings
from app.security import oidc


@pytest.fixture
def google():
    return oidc.provider_config("google", Settings(
        oidc_google_client_id="test-client", oidc_google_client_secret="synthetic-secret",
    ))


def test_state_is_bound_to_browser_and_provider(google):
    cipher = Fernet(Fernet.generate_key())
    callback = "http://localhost:18080/api/v1/auth/oidc/google/callback"
    location, cookie = oidc.begin_sign_in(google, callback, cipher)
    query = parse_qs(urlsplit(location).query)
    state = query["state"][0]
    attempt = oidc.validate_state(google, cipher, cookie, state)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt["verifier"].encode()).digest())
    assert query["code_challenge"] == [challenge.decode().rstrip("=")]
    assert query["nonce"] == [attempt["nonce"]]
    with pytest.raises(HTTPException):
        oidc.validate_state(google, cipher, cookie, "incorrect-state")
    with pytest.raises(HTTPException):
        oidc.validate_state(google, Fernet(Fernet.generate_key()), cookie, state)


@pytest.mark.asyncio
async def test_id_token_verifies_nonce_issuer_and_audience(monkeypatch, google):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    numbers = key.public_key().public_numbers()

    def b64(number):
        return base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).decode().rstrip("=")

    claims = {
        "iss": google.issuer, "aud": google.client_id, "sub": "synthetic-subject",
        "nonce": "expected-nonce", "iat": int(time.time()), "exp": int(time.time()) + 60,
    }

    def provider_response(request):
        if request.method == "POST":
            assert parse_qs(request.content.decode())["code_verifier"] == ["synthetic-verifier"]
            token = jwt.encode(claims, pem, algorithm="RS256", headers={"kid": "test-key"})
            return httpx.Response(200, json={"id_token": token})
        return httpx.Response(200, json={"keys": [
            {"kty": "RSA", "kid": "test-key", "n": b64(numbers.n), "e": b64(numbers.e)},
        ]})

    client_class = httpx.AsyncClient
    monkeypatch.setattr(oidc.httpx, "AsyncClient", lambda **kwargs: client_class(
        transport=httpx.MockTransport(provider_response), **kwargs,
    ))
    callback = "http://localhost:18080/api/v1/auth/oidc/google/callback"
    state = {"nonce": "expected-nonce", "verifier": "synthetic-verifier"}
    assert await oidc.verified_subject(google, callback, "synthetic-code", state) == "synthetic-subject"
    for name in ("nonce", "iss", "aud"):
        original = claims[name]
        claims[name] = "wrong"
        with pytest.raises(HTTPException) as error:
            await oidc.verified_subject(google, callback, "synthetic-code", state)
        assert error.value.status_code == 401
        claims[name] = original
