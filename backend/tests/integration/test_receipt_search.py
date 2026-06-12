"""Integration tests for receipt search/filter/sort against real Mongo."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio

from app.core.indexes import ensure_indexes
from app.models.receipt import Receipt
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
async def repo(mongo_url):
    from motor.motor_asyncio import AsyncIOMotorClient

    client = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    db = client[name]
    await ensure_indexes(db)
    receipts = ReceiptRepository(db)

    def dt(m, d):
        return datetime(2026, m, d, tzinfo=UTC)

    seed = [
        ("Blue Cafe", "food", 5000, dt(1, 10)),
        ("Green Cafe", "food", 12000, dt(1, 20)),
        ("Uber Trip", "transport", 3000, dt(2, 1)),
        ("Shoprite", "groceries", 25000, dt(2, 15)),
    ]
    for merchant, cat, total, when in seed:
        await receipts.create(
            Receipt(
                user_id="u1",
                object_key=f"k-{uuid.uuid4().hex[:6]}",
                merchant=merchant,
                category=cat,
                total_minor=total,
                currency="NGN",
                purchased_at=when,
            )
        )
    yield receipts
    await client.drop_database(name)
    client.close()


async def test_text_search_matches_merchant(repo):
    rows = await repo.list("u1", limit=50, q="cafe")
    assert {r.merchant for r in rows} == {"Blue Cafe", "Green Cafe"}


async def test_category_filter(repo):
    rows = await repo.list("u1", limit=50, category="transport")
    assert [r.merchant for r in rows] == ["Uber Trip"]


async def test_total_range_filter(repo):
    rows = await repo.list("u1", limit=50, min_total=4000, max_total=15000)
    assert {r.merchant for r in rows} == {"Blue Cafe", "Green Cafe"}


async def test_date_range_filter(repo):
    rows = await repo.list("u1", limit=50, date_from=datetime(2026, 2, 1, tzinfo=UTC))
    assert {r.merchant for r in rows} == {"Uber Trip", "Shoprite"}


async def test_sort_by_total_ascending(repo):
    rows = await repo.list("u1", limit=50, sort="total_minor")
    totals = [r.total_minor for r in rows]
    assert totals == sorted(totals)


async def test_sort_by_total_descending(repo):
    rows = await repo.list("u1", limit=50, sort="-total_minor")
    totals = [r.total_minor for r in rows]
    assert totals == sorted(totals, reverse=True)
