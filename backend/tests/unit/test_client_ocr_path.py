"""Client-OCR layer: schema, job payload threading, worker short-circuit."""

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.models.job import Job
from app.models.receipt import Receipt
from app.ocr.base import OcrResult
from app.schemas.receipts import ReceiptCreate
from app.services.extraction_service import ExtractionService
from app.services.receipt_service import ReceiptService
from app.storage.base import ObjectInfo
from app.workers.ocr_worker import process_ocr_job

GOOD_TEXT = "MAMA NKECHI STORES\nTOTAL \u20a64,500.00\n2026-06-01"


# ---------- schema ----------

def test_receipt_create_accepts_client_ocr_fields():
    body = ReceiptCreate(
        object_key="receipts/u/2026/06/x.jpg",
        client_ocr_text=GOOD_TEXT,
        client_ocr_confidence=0.95,
        client_ocr_source="apple_vision",
    )
    assert body.client_ocr_text == GOOD_TEXT


def test_receipt_create_still_forbids_unknown_fields():
    with pytest.raises(ValidationError):
        ReceiptCreate(object_key="k", nonsense="x")


# ---------- service → job payload ----------

class _FakeReceipts:
    async def create(self, receipt):
        self.created = receipt

class _FakeUploads:
    async def verify_object(self, key):
        return ObjectInfo(key=key, size=123, content_type="image/jpeg")

class _FakeQueue:
    def __init__(self):
        self.enqueued = []
    async def enqueue(self, job_type, payload):
        self.enqueued.append((job_type, payload))


def test_create_threads_client_text_into_job_payload():
    queue = _FakeQueue()
    svc = ReceiptService(
        _FakeReceipts(), None, _FakeUploads(), Settings(app_env="local"), queue=queue
    )
    asyncio.run(
        svc.create(
            "user1",
            {
                "object_key": "receipts/u/2026/06/x.jpg",
                "client_ocr_text": GOOD_TEXT,
                "client_ocr_confidence": 0.95,
                "client_ocr_source": "apple_vision",
            },
        )
    )
    job_type, payload = queue.enqueued[0]
    assert job_type == "ocr"
    assert payload["client_ocr_text"] == GOOD_TEXT
    assert payload["client_ocr_source"] == "apple_vision"


def test_create_without_client_text_keeps_payload_lean():
    queue = _FakeQueue()
    svc = ReceiptService(
        _FakeReceipts(), None, _FakeUploads(), Settings(app_env="local"), queue=queue
    )
    asyncio.run(svc.create("user1", {"object_key": "receipts/u/2026/06/x.jpg"}))
    _, payload = queue.enqueued[0]
    assert "client_ocr_text" not in payload


# ---------- worker ----------

class _WReceipts:
    def __init__(self, receipt):
        self._receipt = receipt
        self.updates = []
    async def get(self, user_id, receipt_id):
        return self._receipt
    async def update(self, user_id, receipt_id, changes):
        self.updates.append(changes)
        return self._receipt

class _WUploads:
    def __init__(self):
        self.calls = 0
    async def get_bytes(self, key):
        self.calls += 1
        return b"img-bytes"

class _WProvider:
    def __init__(self, result):
        self._result = result
        self.calls = 0
    async def extract_text(self, image_bytes, content_type):
        self.calls += 1
        return self._result

class _WQueue:
    def __init__(self):
        self.completed = []
    async def complete(self, job_id):
        self.completed.append(job_id)
    async def requeue(self, *a, **k):
        raise AssertionError("should not requeue")
    async def mark_failed(self, *a, **k):
        raise AssertionError("should not fail")


def _run_job(payload, provider_result):
    receipt = Receipt(user_id="u1", object_key="receipts/u/x.jpg")
    receipts = _WReceipts(receipt)
    uploads = _WUploads()
    provider = _WProvider(provider_result)
    queue = _WQueue()
    job = Job(type="ocr", payload=payload, attempts=1)
    asyncio.run(
        process_ocr_job(
            job,
            receipts=receipts,
            uploads=uploads,
            ocr_provider=provider,
            extractor=ExtractionService(),
            queue=queue,
            max_attempts=5,
            retry_backoff_seconds=30,
            review_threshold=0.6,
        )
    )
    return receipts, uploads, provider, queue


def test_confident_client_text_skips_server_ocr_entirely():
    payload = {
        "user_id": "u1",
        "receipt_id": "r1",
        "object_key": "receipts/u/x.jpg",
        "client_ocr_text": GOOD_TEXT,
        "client_ocr_confidence": 0.95,
        "client_ocr_source": "apple_vision",
    }
    receipts, uploads, provider, queue = _run_job(
        payload, OcrResult("never", ["never"], 0.9, "tesseract")
    )
    assert uploads.calls == 0          # fast path: image never downloaded
    assert provider.calls == 0         # no server engine ran
    final = receipts.updates[-1]
    assert final["status"] == "completed"
    assert final["ocr_text"] == GOOD_TEXT
    assert queue.completed


def test_poor_client_text_escalates_to_server_chain():
    payload = {
        "user_id": "u1",
        "receipt_id": "r1",
        "object_key": "receipts/u/x.jpg",
        "client_ocr_text": "zzzz",      # extracts nothing → needs_review → escalate
        "client_ocr_confidence": 0.2,
        "client_ocr_source": "mlkit",
    }
    server = OcrResult(GOOD_TEXT, GOOD_TEXT.splitlines(), 0.92, "rapidocr")
    receipts, uploads, provider, queue = _run_job(payload, server)
    assert uploads.calls == 1
    assert provider.calls == 1
    final = receipts.updates[-1]
    assert final["status"] == "completed"
    assert final["ocr_text"] == GOOD_TEXT  # server extraction won


def test_no_client_text_runs_server_chain_as_before():
    payload = {"user_id": "u1", "receipt_id": "r1", "object_key": "receipts/u/x.jpg"}
    server = OcrResult(GOOD_TEXT, GOOD_TEXT.splitlines(), 0.92, "rapidocr")
    receipts, uploads, provider, _ = _run_job(payload, server)
    assert uploads.calls == 1 and provider.calls == 1
    assert receipts.updates[-1]["status"] == "completed"
