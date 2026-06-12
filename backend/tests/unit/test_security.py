"""Unit tests for password hashing + signed email tokens (no DB / no Docker)."""

from __future__ import annotations

from app.core.config import get_settings
from app.core.security import (
    hash_password,
    make_email_token,
    read_email_token,
    verify_password,
)


def test_hash_and_verify_roundtrip():
    h = hash_password("sup3rsecret")
    assert h != "sup3rsecret"
    assert h.startswith("$argon2")
    assert verify_password(h, "sup3rsecret") is True
    assert verify_password(h, "wrong-password") is False


def test_verify_rejects_garbage_hash():
    assert verify_password("not-a-real-hash", "whatever") is False


def test_email_token_roundtrip():
    settings = get_settings()
    token = make_email_token("user-123", settings)
    assert read_email_token(token, settings) == "user-123"


def test_email_token_tampered_or_garbage_returns_none():
    settings = get_settings()
    token = make_email_token("user-123", settings)
    assert read_email_token(token + "tamper", settings) is None
    assert read_email_token("garbage", settings) is None
