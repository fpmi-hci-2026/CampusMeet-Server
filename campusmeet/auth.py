"""Authentication primitives for Lab 8: password hashing, JWT access tokens, refresh sessions.

* Passwords: PBKDF2-HMAC-SHA256 (stdlib), per-user random salt, constant-time comparison.
* Access token: short-lived JWT (HS256) with ``sub`` (user id), ``role`` and ``sid`` (session id).
* Refresh token: opaque random string; only its SHA-256 hash is stored in ``user_sessions``.
  Every refresh rotates the token; logout revokes the session, which also invalidates
  all access tokens that carry its ``sid``.
"""
import base64
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import jwt

PBKDF2_ITERATIONS = int(os.getenv("CAMPUSMEET_PBKDF2_ITERATIONS", "210000"))
ACCESS_TTL = timedelta(minutes=int(os.getenv("CAMPUSMEET_ACCESS_TTL_MIN", "15")))
REFRESH_TTL = timedelta(days=int(os.getenv("CAMPUSMEET_REFRESH_TTL_DAYS", "14")))
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "campusmeet-api"

_DEV_SECRET = "campusmeet-dev-only-jwt-secret-change-me-2026"
JWT_SECRET = os.getenv("CAMPUSMEET_JWT_SECRET", _DEV_SECRET)
if JWT_SECRET == _DEV_SECRET:
    logging.getLogger(__name__).warning("CAMPUSMEET_JWT_SECRET is not set; using a development-only secret")


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations, base64.b64encode(salt).decode(), base64.b64encode(digest).decode()
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_b64, digest_b64 = encoded.split("$")
    except (ValueError, AttributeError):
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(iterations))
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_access_token(user_id: str, role: str, session_id: str) -> str:
    now = utcnow()
    payload = {
        "iss": JWT_ISSUER,
        "sub": user_id,
        "role": role,
        "sid": session_id,
        "iat": int(now.timestamp()),
        "exp": int((now + ACCESS_TTL).timestamp()),
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Raise ``jwt.PyJWTError`` on any signature, expiry or claim problem."""
    return jwt.decode(
        token,
        JWT_SECRET,
        algorithms=[JWT_ALGORITHM],
        issuer=JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "sid"]},
    )


def looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2 and token.startswith("eyJ")


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
