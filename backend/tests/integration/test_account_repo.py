"""Integration test: account purge cascades across collections (real Mongo)."""

from __future__ import annotations

import shutil
import subprocess
import uuid

import pytest
import pytest_asyncio

from app.core.indexes import (
    AUDIT_LOGS,
    IDEMPOTENCY_KEYS,
    PASSWORD_RESETS,
    REFRESH_TOKENS,
    USERS,
    ensure_indexes,
)
from app.models.receipt import Receipt
from app.queue.mongo_queue import MongoJobQueue
from app.repositories.account_repo import AccountRepository
from app.repositories.receipt_repo import ReceiptRepository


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
    from motor.motor_asyncio import AsyncIOMotorClient

    client = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    database = client[name]
    await ensure_indexes(database)
    yield database
    await client.drop_database(name)
    client.close()


async def _seed_user(db, user_id):
    receipts = ReceiptRepository(db)
    await receipts.create(Receipt(user_id=user_id, object_key=f"{user_id}-a"))
    await receipts.create(Receipt(user_id=user_id, object_key=f"{user_id}-b"))
    await db[USERS].insert_one({"_id": user_id, "email": f"{user_id}@x.com"})
    await db[REFRESH_TOKENS].insert_one(
        {"user_id": user_id, "token_hash": f"h-{user_id}"}
    )
    await db[PASSWORD_RESETS].insert_one(
        {"user_id": user_id, "token_hash": f"h-{user_id}"}
    )
    await db[IDEMPOTENCY_KEYS].insert_one({"user_id": user_id, "key": "k"})
    await db[AUDIT_LOGS].insert_one({"user_id": user_id, "action": "x"})
    await MongoJobQueue(db).enqueue("ocr", {"user_id": user_id, "receipt_id": "r"})


async def test_collect_object_keys_returns_receipt_keys(db):
    await _seed_user(db, "u1")
    keys = await AccountRepository(db).collect_object_keys("u1")
    assert set(keys) == {"u1-a", "u1-b"}


async def test_purge_user_removes_only_target_user(db):
    await _seed_user(db, "u1")
    await _seed_user(db, "u2")

    counts = await AccountRepository(db).purge_user("u1")
    assert counts[USERS] == 1
    assert counts["receipts"] == 2

    for coll, flt in [
        ("receipts", {"user_id": "u1"}),
        (REFRESH_TOKENS, {"user_id": "u1"}),
        (PASSWORD_RESETS, {"user_id": "u1"}),
        (IDEMPOTENCY_KEYS, {"user_id": "u1"}),
        (AUDIT_LOGS, {"user_id": "u1"}),
        ("jobs", {"payload.user_id": "u1"}),
        (USERS, {"_id": "u1"}),
    ]:
        assert await db[coll].count_documents(flt) == 0

    assert await db["receipts"].count_documents({"user_id": "u2"}) == 2
    assert await db[USERS].count_documents({"_id": "u2"}) == 1
    assert await db["jobs"].count_documents({"payload.user_id": "u2"}) == 1
