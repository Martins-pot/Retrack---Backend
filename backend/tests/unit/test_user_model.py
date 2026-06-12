"""Unit tests for domain models + index specs (no database required)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.indexes import REFRESH_TOKENS, USERS, ensure_indexes
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.user_repo import UserRepository


def test_user_email_is_normalized():
    u = User(email="  Alice@Example.COM ", password_hash="h")
    assert u.email == "alice@example.com"


def test_user_defaults():
    u = User(email="a@b.com", password_hash="h")
    assert u.email_verified is False
    assert u.token_version == 0
    assert u.home_currency == "NGN"
    assert isinstance(u.created_at, datetime)
    assert len(u.id) == 32


def test_user_doc_roundtrip():
    u = User(email="a@b.com", password_hash="h")
    doc = UserRepository._to_doc(u)
    assert doc["_id"] == u.id and "id" not in doc
    back = UserRepository._from_doc(doc)
    assert back.id == u.id and back.email == "a@b.com"


def test_refresh_token_doc_roundtrip():
    t = RefreshToken(
        user_id="u1", token_hash="hh",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    doc = RefreshTokenRepository._to_doc(t)
    assert doc["_id"] == t.id and "id" not in doc
    back = RefreshTokenRepository._from_doc(doc)
    assert back.user_id == "u1" and back.token_hash == "hh"


class _FakeCol:
    def __init__(self):
        self.indexes = []

    async def create_index(self, keys, **kw):
        self.indexes.append((keys, kw))
        return kw.get("name", "ix")


class _FakeDB:
    def __init__(self):
        self.cols: dict[str, _FakeCol] = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _FakeCol())


async def test_ensure_indexes_specs():
    db = _FakeDB()
    await ensure_indexes(db)

    users = db.cols[USERS].indexes
    assert ("email", {"unique": True, "name": "uq_email"}) in users

    by_name = {kw["name"]: (keys, kw) for keys, kw in db.cols[REFRESH_TOKENS].indexes}
    assert by_name["uq_token_hash"][1]["unique"] is True
    assert by_name["ttl_expires_at"][0] == "expires_at"
    assert by_name["ttl_expires_at"][1]["expireAfterSeconds"] == 0
    assert "ix_family_id" in by_name
