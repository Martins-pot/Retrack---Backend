"""Integration tests for spend analytics (real Mongo aggregations)."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio

from app.core.indexes import ensure_indexes
from app.models.receipt import Receipt
from app.repositories.analytics_repo import AnalyticsRepository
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
async def repos(mongo_url):
    from motor.motor_asyncio import AsyncIOMotorClient

    client = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    db = client[name]
    await ensure_indexes(db)
    receipts = ReceiptRepository(db)

    def dt(m, d):
        return datetime(2026, m, d, tzinfo=UTC)

    seed = [
        ("u1", "NGN", "food", 50000, dt(1, 15), "completed"),
        ("u1", "NGN", "food", 30000, dt(1, 20), "completed"),
        ("u1", "NGN", "transport", 20000, dt(2, 10), "completed"),
        ("u1", "USD", "food", 1000, dt(1, 25), "completed"),
        ("u1", "NGN", None, 10000, dt(2, 5), "needs_review"),
        ("u2", "NGN", "food", 70000, dt(1, 15), "completed"),
    ]
    for user, cur, cat, total, when, st in seed:
        await receipts.create(
            Receipt(
                user_id=user,
                object_key=f"k-{uuid.uuid4().hex[:6]}",
                currency=cur,
                category=cat,
                total_minor=total,
                purchased_at=when,
                status=st,
            )
        )
    await receipts.create(Receipt(user_id="u1", object_key="no-total", currency="NGN"))
    deleted = await receipts.create(
        Receipt(user_id="u1", object_key="del", currency="NGN", total_minor=99999)
    )
    await receipts.soft_delete("u1", deleted.id)

    yield AnalyticsRepository(db)
    await client.drop_database(name)
    client.close()


async def test_summary_groups_per_currency_and_scopes_user(repos):
    rows = {r["currency"]: r for r in await repos.summary("u1")}
    assert rows["NGN"]["total_minor"] == 110000
    assert rows["NGN"]["count"] == 4
    assert rows["USD"]["total_minor"] == 1000
    assert all(r["total_minor"] != 70000 for r in rows.values())


async def test_by_category_groups_currency_and_category(repos):
    rows = await repos.by_category("u1")
    food_ngn = next(
        r for r in rows if r["currency"] == "NGN" and r["category"] == "food"
    )
    assert food_ngn["total_minor"] == 80000 and food_ngn["count"] == 2
    assert any(r["category"] is None for r in rows)


async def test_by_month_buckets_by_purchase_month(repos):
    rows = {(r["month"], r["currency"]): r for r in await repos.by_month("u1")}
    assert rows[("2026-01", "NGN")]["total_minor"] == 80000
    assert rows[("2026-02", "NGN")]["total_minor"] == 30000
    assert rows[("2026-01", "USD")]["total_minor"] == 1000


async def test_summary_respects_date_range(repos):
    rows = {
        r["currency"]: r
        for r in await repos.summary("u1", date_from=datetime(2026, 2, 1, tzinfo=UTC))
    }
    assert rows["NGN"]["total_minor"] == 30000
