"""Day-11 hardening: fallback chain, review routing, dead-letter, reprocess."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.config import get_settings
from app.models.job import Job
from app.models.receipt import Receipt
from app.ocr.base import OcrProvider, OcrResult
from app.ocr.fallback import FallbackOcrProvider
from app.ocr.paddle import PaddleOcrProvider
from app.ocr.tesseract import TesseractOcrProvider
from app.services.extraction_service import ExtractionService, should_review
from app.services.receipt_service import ReceiptService
from app.workers.ocr_worker import process_ocr_job


class StubProvider(OcrProvider):
    def __init__(self, text="", confidence=0.9, exc=None):
        self.text, self.confidence, self.exc = text, confidence, exc

    async def extract_text(self, image_bytes, content_type):
        if self.exc:
            raise self.exc
        lines = [ln.strip() for ln in self.text.splitlines() if ln.strip()]
        return OcrResult(
            full_text=self.text, lines=lines, confidence=self.confidence, provider="stub"
        )


async def test_fallback_uses_primary_when_it_returns_text():
    chain = FallbackOcrProvider([StubProvider("PRIMARY"), StubProvider("SECONDARY")])
    result = await chain.extract_text(b"x", "image/png")
    assert result.full_text == "PRIMARY"


async def test_fallback_skips_provider_that_raises():
    chain = FallbackOcrProvider(
        [StubProvider(exc=RuntimeError("vision down")), StubProvider("SECONDARY")]
    )
    result = await chain.extract_text(b"x", "image/png")
    assert result.full_text == "SECONDARY"


async def test_fallback_skips_provider_that_returns_empty():
    chain = FallbackOcrProvider([StubProvider(""), StubProvider("SECONDARY")])
    result = await chain.extract_text(b"x", "image/png")
    assert result.full_text == "SECONDARY"


async def test_fallback_returns_first_when_all_empty():
    chain = FallbackOcrProvider(
        [StubProvider("", confidence=0.11), StubProvider("", confidence=0.22)]
    )
    result = await chain.extract_text(b"x", "image/png")
    assert result.full_text == "" and result.confidence == 0.11


async def test_fallback_raises_when_all_providers_raise():
    chain = FallbackOcrProvider(
        [StubProvider(exc=RuntimeError("a")), StubProvider(exc=RuntimeError("b"))]
    )
    with pytest.raises(RuntimeError, match="b"):
        await chain.extract_text(b"x", "image/png")


def test_fallback_requires_at_least_one_provider():
    with pytest.raises(ValueError):
        FallbackOcrProvider([])


async def test_tesseract_raises_clear_error_when_not_installed():
    with pytest.raises(RuntimeError, match="Tesseract OCR is not available"):
        await TesseractOcrProvider().extract_text(b"x", "image/png")


async def test_paddle_raises_clear_error_when_not_installed():
    with pytest.raises(RuntimeError, match="PaddleOCR is not installed"):
        await PaddleOcrProvider().extract_text(b"x", "image/png")


def test_should_review_decision():
    assert should_review(0.5, 1000, 0.6) is True
    assert should_review(0.9, None, 0.6) is True
    assert should_review(0.9, 1000, 0.6) is False
    assert should_review(0.6, 1000, 0.6) is False


class FakeReceipts:
    def __init__(self):
        self.store: dict[str, Receipt] = {}

    async def create(self, r):
        self.store[r.id] = r
        return r

    async def get(self, user_id, receipt_id):
        r = self.store.get(receipt_id)
        return r if r and r.user_id == user_id and r.deleted_at is None else None

    async def update(self, user_id, receipt_id, changes):
        r = await self.get(user_id, receipt_id)
        if r is None:
            return None
        u = r.model_copy(update={**changes, "version": r.version + 1})
        self.store[receipt_id] = u
        return u


class FakeQueue:
    def __init__(self):
        self.enqueued, self.completed, self.requeued, self.failed = [], [], [], []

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


class FakeUploads:
    async def get_bytes(self, key):
        return b"image-bytes"


def _job(receipt_id, attempts=1):
    return Job(
        type="ocr",
        payload={"user_id": "u1", "receipt_id": receipt_id, "object_key": "k"},
        attempts=attempts,
    )


async def _run(job, receipts, queue, *, ocr, threshold=0.6, max_attempts=5):
    await process_ocr_job(
        job,
        receipts=receipts,
        uploads=FakeUploads(),
        ocr_provider=ocr,
        extractor=ExtractionService(),
        queue=queue,
        max_attempts=max_attempts,
        retry_backoff_seconds=30,
        review_threshold=threshold,
    )


async def test_worker_routes_missing_total_to_needs_review():
    receipts, queue = FakeReceipts(), FakeQueue()
    r = await receipts.create(Receipt(user_id="u1", object_key="k"))
    await _run(_job(r.id), receipts, queue, ocr=StubProvider("CORNER STORE\n", confidence=0.95))
    assert receipts.store[r.id].status == "needs_review"


async def test_worker_routes_low_confidence_to_needs_review():
    receipts, queue = FakeReceipts(), FakeQueue()
    r = await receipts.create(Receipt(user_id="u1", object_key="k"))
    await _run(
        _job(r.id),
        receipts,
        queue,
        ocr=StubProvider("STORE\nTOTAL ₦100.00\n", confidence=0.1),
    )
    done = receipts.store[r.id]
    assert done.status == "needs_review"
    assert done.total_minor == 10000


async def test_worker_completes_when_confident_and_total_present():
    receipts, queue = FakeReceipts(), FakeQueue()
    r = await receipts.create(Receipt(user_id="u1", object_key="k"))
    await _run(
        _job(r.id),
        receipts,
        queue,
        ocr=StubProvider("SHOPRITE\n12/05/2026\nTOTAL ₦800.00\n", confidence=0.97),
    )
    assert receipts.store[r.id].status == "completed"


async def test_worker_stores_error_on_dead_letter():
    receipts, queue = FakeReceipts(), FakeQueue()
    r = await receipts.create(Receipt(user_id="u1", object_key="k"))
    await _run(
        _job(r.id, attempts=5),
        receipts,
        queue,
        ocr=StubProvider(exc=RuntimeError("boom-vision")),
        max_attempts=5,
    )
    done = receipts.store[r.id]
    assert done.status == "failed"
    assert done.ocr_error is not None and "boom-vision" in done.ocr_error
    assert len(queue.failed) == 1


class FakeIdem:
    async def get(self, u, k):
        return None

    async def try_create(self, rec):
        return True

    async def delete(self, i):
        pass


async def test_reprocess_resets_status_and_enqueues():
    receipts, queue = FakeReceipts(), FakeQueue()
    r = await receipts.create(
        Receipt(
            user_id="u1",
            object_key="k",
            status="failed",
            ocr_error="prev failure",
            updated_at=datetime.now(UTC),
        )
    )
    service = ReceiptService(receipts, FakeIdem(), None, get_settings(), queue=queue)
    updated = await service.reprocess("u1", r.id)
    assert updated.status == "processing"
    assert updated.ocr_error is None
    assert len(queue.enqueued) == 1
    assert queue.enqueued[0].payload["receipt_id"] == r.id
