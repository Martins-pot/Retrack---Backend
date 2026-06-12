"""Password hashing, JWT access tokens, and signed links.

- Passwords: argon2id.
- Email-verification / reset links: itsdangerous signed, time-limited tokens.
- Access tokens: JWT (HS256) with a 15-minute TTL.
- Refresh tokens: opaque high-entropy strings, stored only as SHA-256 hashes.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.core.config import Settings

_ph = PasswordHasher()
_EMAIL_SALT = "email-verify"
_JWT_ALGO = "HS256"

# Used to equalize timing when an email is not found, so login latency does not
# leak whether an account exists (no user-enumeration via timing).
DUMMY_PASSWORD_HASH = _ph.hash("dummy-password-to-equalize-timing")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key, salt=_EMAIL_SALT)


def make_email_token(user_id: str, settings: Settings) -> str:
    return _serializer(settings).dumps(user_id)


def read_email_token(token: str, settings: Settings) -> str | None:
    try:
        return _serializer(settings).loads(
            token, max_age=settings.email_verification_ttl_seconds
        )
    except (BadSignature, SignatureExpired):
        return None


def create_access_token(
    *, user_id: str, email_verified: bool, token_version: int, settings: Settings
) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "email_verified": email_verified,
        "token_version": token_version,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + timedelta(seconds=settings.access_token_ttl_seconds),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=_JWT_ALGO)


def decode_access_token(token: str, settings: Settings) -> dict | None:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[_JWT_ALGO])
    except jwt.PyJWTError:
        return None


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
