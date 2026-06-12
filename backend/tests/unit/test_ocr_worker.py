"""Unit tests for the OCR worker + enqueue-on-create (no Docker)."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import get_settings
from app.models.job import Job
from app.models.receipt import Receipt
from app.ocr.base import OcrResult
from app.services.extraction_service import ExtractionService
from app.services.receipt_service import ReceiptService
from app.storage.base import ObjectInfo
from app.workers.ocr_worker import process_ocr_job

RECEIPT_TEXT = "SHOPRITE LEKKI\n12/05/2026\nTOTAL ₦800.00\n"


class FakeReceipts:
    def __init__(self) -> None:
        self.store: dict[str, Receipt] = {}

    async def create(self, r: Receipt) -> Receipt:
        self.store[r.id] = r
        return r

    async def get(self, user_id, receipt_id):
        r = self.store.get(receipt_id)
        if r and r.user_id == user_id and r.deleted_at is None:
            return r
        return None

    async def update(self, user_id, receipt_id, changes):
        r = await self.get(user_id, receipt_id)
        if r is None:
            return None
        updated = r.model_copy(
            update={**changes, "version": r.version + 1, "updated_at": datetime.now(UTC)}
        )
        self.store[receipt_id] = updated
        return updated


class FakeQueue:
    def __init__(self) -> None:
        self.enqueued: list[Job] = []
        self.completed: list[str] = []
        self.requeued: list[tuple[str, str, int]] = []
        self.failed: list[tuple[str, str]] = []

    async def enqueue(self, job_type, payload, *, available_in=0):
        job = Job(type=job_type, payload=payload)
        self.enqueued.append(job)
        return job

    async def claim(self, job_types, *, lease_seconds):
        return None

    async def complete(self, job_id):
        self.completed.append(job_id)

    async def requeue(self, job_id, error, *, available_in):
        self.requeued.append((job_id, error, available_in))

    async def mark_failed(self, job_id, error):
        self.failed.append((job_id, error))


class FakeOcr:
    def __init__(self, text=RECEIPT_TEXT, confidence=0.9, exc=None):
        self.text, self.confidence, self.exc = text, confidence, exc

    async def extract_text(self, data, content_type):
        if self.exc:
            raise self.exc
        lines = [ln.strip() for ln in self.text.splitlines() if ln.strip()]
        return OcrResult(
            full_text=self.text, lines=lines, confidence=self.confidence, provider="fake"
        )


class FakeUploads:
    async def get_bytes(self, key):
        return b"image-bytes"


def _job(receipt_id, attempts=1):
    return Job(
        type="ocr",
        payload={"user_id": "u1", "receipt_id": receipt_id, "object_key": "obj-key"},
        attempts=attempts,
    )


async def _run(job, receipts, queue, *, ocr=None, max_attempts=5):
    await process_ocr_job(
        job,
        receipts=receipts,
        uploads=FakeUploads(),
        ocr_provider=ocr or FakeOcr(),
        extractor=ExtractionService(),
        queue=queue,
        max_attempts=max_attempts,
        retry_backoff_seconds=30,
    )


async def test_worker_completes_and_fills_fields():
    receipts, queue = FakeReceipts(), FakeQueue()
    receipt = await receipts.create(Receipt(user_id="u1", object_key="obj-key"))
    await _run(_job(receipt.id), receipts, queue)

    done = receipts.store[receipt.id]
    assert done.status == "completed"
    assert done.merchant == "SHOPRITE LEKKI"
    assert done.total_minor == 80000
    assert done.currency == "NGN"
    assert done.purchased_at == datetime(2026, 5, 12, tzinfo=UTC)
    assert done.ocr_confidence == 0.9
    assert done.extraction_confidence is not None
    assert len(queue.completed) == 1


async def test_worker_respects_sticky_fields():
    receipts, queue = FakeReceipts(), FakeQueue()
    receipt = await receipts.create(
        Receipt(
            user_id="u1",
            object_key="obj-key",
            merchant="My Cafe",
            user_overridden_fields=["merchant"],
        )
    )
    await _run(_job(receipt.id), receipts, queue)

    done = receipts.store[receipt.id]
    assert done.merchant == "My Cafe"  # sticky: OCR did not overwrite
    assert done.total_minor == 80000   # non-sticky filled by OCR
    assert done.status == "completed"


async def test_worker_retries_on_transient_error():
    receipts, queue = FakeReceipts(), FakeQueue()
    receipt = await receipts.create(Receipt(user_id="u1", object_key="obj-key"))
    await _run(
        _job(receipt.id, attempts=1),
        receipts,
        queue,
        ocr=FakeOcr(exc=RuntimeError("vision down")),
    )
    assert len(queue.requeued) == 1
    assert queue.failed == []
    assert receipts.store[receipt.id].status == "processing"


async def test_worker_dead_letters_after_max_attempts():
    receipts, queue = FakeReceipts(), FakeQueue()
    receipt = await receipts.create(Receipt(user_id="u1", object_key="obj-key"))
    await _run(
        _job(receipt.id, attempts=5),
        receipts,
        queue,
        ocr=FakeOcr(exc=RuntimeError("vision down")),
        max_attempts=5,
    )
    assert len(queue.failed) == 1
    assert queue.requeued == []
    assert receipts.store[receipt.id].status == "failed"


async def test_worker_completes_job_when_receipt_missing():
    receipts, queue = FakeReceipts(), FakeQueue()
    await _run(_job("ghost-id"), receipts, queue)
    assert len(queue.completed) == 1
    assert queue.requeued == [] and queue.failed == []


class CreateUploads:
    async def verify_object(self, key):
        return ObjectInfo(key=key, size=1234, content_type="image/jpeg")


async def test_create_enqueues_ocr_job():
    receipts, queue = FakeReceipts(), FakeQueue()

    class FakeIdem:
        async def get(self, u, k):
            return None

        async def try_create(self, rec):
            return True

        async def delete(self, i):
            pass

    service = ReceiptService(
        receipts, FakeIdem(), CreateUploads(), get_settings(), queue=queue
    )
    receipt, replayed = await service.create("u1", {"object_key": "obj-key"})
    assert replayed is False
    assert len(queue.enqueued) == 1
    job = queue.enqueued[0]
    assert job.type == "ocr"
    assert job.payload["receipt_id"] == receipt.id
