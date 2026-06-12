"""Integration tests for the Mongo job queue + end-to-end OCR pipeline.

Verifies atomic claiming, lease recovery, retry/dead-letter transitions against
real Mongo, then runs the worker (`run_once`) over a real queue + real receipt
repo with OCR and storage faked. Requires Docker; skipped otherwise.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio

from app.core.config import get_settings
from app.core.indexes import JOBS, ensure_indexes
from app.models.receipt import Receipt
from app.ocr.base import OcrResult
from app.queue.mongo_queue import MongoJobQueue
from app.repositories.receipt_repo import ReceiptRepository
from app.services.extraction_service import ExtractionService
from app.workers.runner import WorkerDeps, run_once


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


class FakeOcr:
    async def extract_text(self, data, content_type):
        text = "SHOPRITE LEKKI\n12/05/2026\nTOTAL ₦800.00\n"
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return OcrResult(full_text=text, lines=lines, confidence=0.9, provider="fake")


class FakeUploads:
    async def get_bytes(self, key):
        return b"image-bytes"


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


async def test_claim_is_atomic_and_single_winner(db):
    queue = MongoJobQueue(db)
    await queue.enqueue("ocr", {"n": 1})
    first = await queue.claim(["ocr"], lease_seconds=60)
    second = await queue.claim(["ocr"], lease_seconds=60)
    assert first is not None
    assert second is None  # the only job is already leased
    assert first.status == "processing" and first.attempts == 1


async def test_delayed_job_not_claimable_until_due(db):
    queue = MongoJobQueue(db)
    await queue.enqueue("ocr", {"n": 1}, available_in=120)
    assert await queue.claim(["ocr"], lease_seconds=60) is None


async def test_stale_lease_is_reclaimable(db):
    queue = MongoJobQueue(db)
    job = await queue.enqueue("ocr", {"n": 1})
    await db[JOBS].update_one(
        {"_id": job.id},
        {"$set": {"status": "processing", "locked_until": datetime(2000, 1, 1, tzinfo=UTC)}},
    )
    reclaimed = await queue.claim(["ocr"], lease_seconds=60)
    assert reclaimed is not None and reclaimed.id == job.id


async def test_requeue_and_mark_failed_transitions(db):
    queue = MongoJobQueue(db)
    job = await queue.enqueue("ocr", {"n": 1})
    await queue.claim(["ocr"], lease_seconds=60)
    await queue.requeue(job.id, "boom", available_in=0)
    doc = await db[JOBS].find_one({"_id": job.id})
    assert doc["status"] == "queued" and doc["last_error"] == "boom"
    await queue.claim(["ocr"], lease_seconds=60)
    await queue.mark_failed(job.id, "fatal")
    doc = await db[JOBS].find_one({"_id": job.id})
    assert doc["status"] == "failed" and doc["last_error"] == "fatal"


async def test_run_once_processes_receipt_end_to_end(db):
    receipts = ReceiptRepository(db)
    queue = MongoJobQueue(db)
    receipt = await receipts.create(Receipt(user_id="u1", object_key="obj-key"))
    await queue.enqueue(
        "ocr", {"user_id": "u1", "receipt_id": receipt.id, "object_key": "obj-key"}
    )

    deps = WorkerDeps(
        receipts=receipts,
        uploads=FakeUploads(),
        ocr_provider=FakeOcr(),
        extractor=ExtractionService(),
        queue=queue,
        settings=get_settings(),
    )
    handled = await run_once(deps)
    assert handled is True

    done = await receipts.get("u1", receipt.id)
    assert done.status == "completed"
    assert done.merchant == "SHOPRITE LEKKI"
    assert done.total_minor == 80000
    assert await queue.claim(["ocr"], lease_seconds=60) is None
