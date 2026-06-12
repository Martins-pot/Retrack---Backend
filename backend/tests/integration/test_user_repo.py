"""Integration tests for the user + refresh-token repositories.

Spins up a throwaway MongoDB via testcontainers, so the suite is hermetic and
never touches the dev compose stack. Requires a running Docker daemon; if none
is available the module is skipped rather than failed.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.errors import ConflictError
from app.core.indexes import ensure_indexes
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.user_repo import UserRepository


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode
            == 0
        )
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _docker_available(), reason="Docker daemon not available"
)


@pytest.fixture(scope="session")
def mongo_url():
    from testcontainers.mongodb import MongoDbContainer

    with MongoDbContainer("mongo:7") as mongo:
        yield mongo.get_connection_url()


@pytest_asyncio.fixture
async def db(mongo_url):
    client = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    database = client[name]
    await ensure_indexes(database)
    try:
        yield database
    finally:
        await client.drop_database(name)
        client.close()


def _user(email: str = "user@example.com") -> User:
    return User(email=email, password_hash="hashed")


async def test_create_and_fetch_by_email(db):
    repo = UserRepository(db)
    created = await repo.create(_user("Alice@Example.com"))
    assert created.email == "alice@example.com"

    fetched = await repo.get_by_email("alice@example.com")
    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.home_currency == "NGN"
    assert fetched.email_verified is False


async def test_get_by_id_and_missing(db):
    repo = UserRepository(db)
    created = await repo.create(_user("bob@example.com"))
    assert (await repo.get_by_id(created.id)).email == "bob@example.com"
    assert await repo.get_by_id("does-not-exist") is None


async def test_email_lookup_is_case_insensitive(db):
    repo = UserRepository(db)
    await repo.create(_user("carol@example.com"))
    assert await repo.get_by_email("CAROL@EXAMPLE.COM") is not None


async def test_duplicate_email_raises_conflict(db):
    repo = UserRepository(db)
    await repo.create(_user("dup@example.com"))
    with pytest.raises(ConflictError):
        await repo.create(_user("DUP@Example.com"))


async def test_unique_and_ttl_indexes_exist(db):
    user_ix = await db["users"].index_information()
    assert any(
        spec["key"] == [("email", 1)] and spec.get("unique")
        for spec in user_ix.values()
    )
    rt_ix = await db["refresh_tokens"].index_information()
    assert any("expireAfterSeconds" in spec for spec in rt_ix.values())


async def test_refresh_token_create_and_lookup(db):
    repo = RefreshTokenRepository(db)
    token = RefreshToken(
        user_id="u1",
        token_hash="hash-123",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    await repo.create(token)
    found = await repo.get_by_hash("hash-123")
    assert found is not None
    assert found.user_id == "u1"
    assert await repo.get_by_hash("nope") is None
