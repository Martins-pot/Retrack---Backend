"""OCR job processor.

Moves a receipt ``uploaded -> processing -> completed``: download the object,
run the OCR provider, extract fields, and merge them through the sticky rule
(never clobbering a user's edit). Errors are retried with backoff until
``max_attempts``, after which the receipt is marked ``failed`` and the job is
dead-lettered. Decoupled from concrete infrastructure for testability.
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.models.job import Job
from app.services.extraction_service import merge_extraction, should_review

log = get_logger("app.worker.ocr")


async def process_ocr_job(
    job: Job,
    *,
    receipts,
    uploads,
    ocr_provider,
    extractor,
    queue,
    max_attempts: int,
    retry_backoff_seconds: int,
    review_threshold: float = 0.0,
    retry_backoff_cap_seconds: int = 3600,
) -> None:
    payload = job.payload
    user_id = payload["user_id"]
    receipt_id = payload["receipt_id"]

    receipt = await receipts.get(user_id, receipt_id)
    if receipt is None:
        # Receipt deleted before OCR ran — nothing to do.
        await queue.complete(job.id)
        return

    try:
        marked = await receipts.update(user_id, receipt_id, {"status": "processing"})
        if marked is None:
            await queue.complete(job.id)
            return

        image = await uploads.get_bytes(receipt.object_key)
        ocr = await ocr_provider.extract_text(
            image, receipt.content_type or "image/jpeg"
        )
        extraction = extractor.extract(ocr)

        changes = merge_extraction(receipt, extraction)
        final_total = changes.get("total_minor", receipt.total_minor)
        status = (
            "needs_review"
            if should_review(extraction.confidence, final_total, review_threshold)
            else "completed"
        )
        changes.update(
            {
                "status": status,
                "ocr_text": extraction.raw_text,
                "ocr_confidence": ocr.confidence,
                "extraction_confidence": extraction.confidence,
                "ocr_error": None,
            }
        )
        await receipts.update(user_id, receipt_id, changes)
        await queue.complete(job.id)
        log.info("ocr_job_done", extra={"receipt_id": receipt_id})
    except Exception as exc:  # noqa: BLE001 — any failure feeds the retry policy.
        log.warning(
            "ocr_job_error", extra={"receipt_id": receipt_id, "error": str(exc)}
        )
        if job.attempts >= max_attempts:
            await receipts.update(
                user_id, receipt_id, {"status": "failed", "ocr_error": str(exc)[:500]}
            )
            await queue.mark_failed(job.id, str(exc))
        else:
            backoff = min(
                retry_backoff_seconds * (2 ** (job.attempts - 1)),
                retry_backoff_cap_seconds,
            )
            await queue.requeue(job.id, str(exc), available_in=backoff)
