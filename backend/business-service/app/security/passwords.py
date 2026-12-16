"""Adaptive password hashing with transparent legacy-hash migration."""

from __future__ import annotations

import base64
import hashlib
import hmac
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError


ALGORITHM = "pbkdf2_sha256"
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    if not password:
        raise ValueError("Password must not be empty")
    return _hasher.hash(password)


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def verify_password(password: str, encoded: str) -> bool:
    if encoded.startswith("$argon2id$"):
        try:
            return _hasher.verify(encoded, password)
        except (VerificationError, InvalidHashError):
            return False
    return _verify_pbkdf2(password, encoded)


def _verify_pbkdf2(password: str, encoded: str) -> bool:
    try:
        algorithm, iteration_text, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        iterations = int(iteration_text)
        if iterations < 100_000:
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _decode(salt_text), iterations
        )
        return hmac.compare_digest(actual, _decode(digest_text))
    except (TypeError, ValueError):
        return False


def is_legacy_sha256(encoded: str) -> bool:
    return len(encoded) == 64 and all(char in "0123456789abcdefABCDEF" for char in encoded)


def verify_with_legacy(password: str, encoded: str) -> tuple[bool, bool]:
    """Return (valid, needs_rehash) for current and legacy password hashes."""
    if encoded.startswith("$argon2id$"):
        valid = verify_password(password, encoded)
        return valid, valid and _hasher.check_needs_rehash(encoded)
    if encoded.startswith(f"{ALGORITHM}$"):
        valid = _verify_pbkdf2(password, encoded)
        return valid, valid
    if is_legacy_sha256(encoded):
        legacy = hashlib.sha256(password.encode("utf-8")).hexdigest()
        valid = hmac.compare_digest(legacy, encoded.lower())
        return valid, valid
    return False, False
