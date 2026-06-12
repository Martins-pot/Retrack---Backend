"""Worker runner — claim jobs and dispatch them by type.

``run_once`` claims a single job and processes it (used in tests);
``run_forever`` is the deployment loop. The ``__main__`` entrypoint stands up the
same dependencies the API uses (Mongo + storage) and runs the loop, so the
worker is launched with ``python -m app.workers.runner``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger
from app.workers.ocr_worker import process_ocr_job

log = get_logger("app.worker")


@dataclass
class WorkerDeps:
    receipts: Any
    uploads: Any
    ocr_provider: Any
    extractor: Any
    queue: Any
    settings: Settings


async def run_once(deps: WorkerDeps) -> bool:
    """Claim and process one job. Returns True if a job was handled."""
    job = await deps.queue.claim(
        ["ocr"], lease_seconds=deps.settings.job_lease_seconds
    )
    if job is None:
        return False
    if job.type == "ocr":
        await process_ocr_job(
            job,
            receipts=deps.receipts,
            uploads=deps.uploads,
            ocr_provider=deps.ocr_provider,
            extractor=deps.extractor,
            queue=deps.queue,
            max_attempts=deps.settings.job_max_attempts,
            retry_backoff_seconds=deps.settings.job_retry_backoff_seconds,
            review_threshold=deps.settings.ocr_review_threshold,
            retry_backoff_cap_seconds=deps.settings.job_retry_backoff_cap_seconds,
        )
    else:
        await deps.queue.mark_failed(job.id, f"unknown job type: {job.type}")
    return True


async def run_forever(deps: WorkerDeps, stop_event: asyncio.Event | None = None) -> None:
    log.info("worker_started")
    while stop_event is None or not stop_event.is_set():
        processed = await run_once(deps)
        if not processed:
            await asyncio.sleep(deps.settings.job_poll_interval_seconds)


async def _main() -> None:
    from app.core import db
    from app.core.config import get_settings
    from app.core.logging import configure_logging
    from app.ocr.google_vision import build_ocr_provider
    from app.queue.mongo_queue import MongoJobQueue
    from app.repositories.receipt_repo import ReceiptRepository
    from app.services.extraction_service import ExtractionService
    from app.services.upload_service import UploadService
    from app.storage import s3_storage

    settings = get_settings()
    configure_logging(settings.log_level)
    await db.connect(settings)
    s3_storage.configure(settings)
    deps = WorkerDeps(
        receipts=ReceiptRepository(db.get_db()),
        uploads=UploadService(s3_storage.get_storage(), settings),
        ocr_provider=build_ocr_provider(settings),
        extractor=ExtractionService(),
        queue=MongoJobQueue(db.get_db(), default_max_attempts=settings.job_max_attempts),
        settings=settings,
    )
    try:
        await run_forever(deps)
    finally:
        await db.disconnect()


if __name__ == "__main__":
    asyncio.run(_main())
