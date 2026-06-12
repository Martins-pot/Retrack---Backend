"""Unit tests for JWT access tokens + refresh-token helpers (no DB / no Docker)."""

from __future__ import annotations

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_token,
)


def test_access_token_roundtrip_carries_claims():
    s = get_settings()
    token = create_access_token(
        user_id="user-1", email_verified=True, token_version=3, settings=s
    )
    claims = decode_access_token(token, s)
    assert claims is not None
    assert claims["sub"] == "user-1"
    assert claims["email_verified"] is True
    assert claims["token_version"] == 3
    assert "jti" in claims and "exp" in claims and "iat" in claims


def test_tampered_token_returns_none():
    s = get_settings()
    token = create_access_token(
        user_id="u", email_verified=True, token_version=0, settings=s
    )
    assert decode_access_token(token + "x", s) is None
    assert decode_access_token("garbage", s) is None


def test_expired_token_returns_none():
    s = get_settings()
    expired = s.model_copy(update={"access_token_ttl_seconds": -10})
    token = create_access_token(
        user_id="u", email_verified=True, token_version=0, settings=expired
    )
    assert decode_access_token(token, s) is None


def test_wrong_secret_returns_none():
    s = get_settings()
    other = s.model_copy(update={"secret_key": "a-totally-different-secret-key-32chars+"})
    token = create_access_token(
        user_id="u", email_verified=True, token_version=0, settings=other
    )
    assert decode_access_token(token, s) is None


def test_refresh_token_unique_and_hash_stable():
    a, b = generate_refresh_token(), generate_refresh_token()
    assert a != b and len(a) > 20
    assert hash_token(a) == hash_token(a)
    assert hash_token(a) != hash_token(b)
    assert len(hash_token(a)) == 64
