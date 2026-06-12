"""Receipt service — the core receipt workflow.

Create is idempotent and phantom-proof:

* **Phantom-proof.** Before persisting, the referenced object is HEAD-verified in
  storage (type + size), so a receipt can never point at an object that was
  never really uploaded.
* **Idempotent.** With an ``Idempotency-Key`` the create is replay-safe. A
  sequential retry returns the original receipt; a concurrent retry is
  serialized by the unique ``(user_id, key)`` index — the loser returns the
  winner's receipt, so a retry never creates a duplicate. Reusing a key with a
  different body is a conflict.

Updates honour the "sticky fields" rule: any content field a user edits is
recorded in ``user_overridden_fields`` so a later OCR pass won't overwrite the
human's correction. Deletes are soft (tombstone) and also purge the stored
object.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.models.idempotency import IdempotencyKey
from app.models.receipt import Receipt
from app.queue.base import JobQueue
from app.repositories.audit_log_repo import AuditLogRepository
from app.repositories.idempotency_repo import IdempotencyRepository
from app.repositories.receipt_repo import ReceiptRepository
from app.services.auth_service import AuditContext
from app.services.upload_service import UploadService

# Fields that represent human-entered data worth protecting from OCR overwrite.
STICKY_FIELDS = frozenset(
    {"merchant", "total_minor", "currency", "purchased_at", "category", "note", "tags"}
)


def fingerprint(payload: dict) -> str:
    """Stable SHA-256 of a request body, independent of key order."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class ReceiptPage:
    items: list[Receipt]
    has_more: bool


class ReceiptService:
    def __init__(
        self,
        receipts: ReceiptRepository,
        idempotency: IdempotencyRepository,
        uploads: UploadService,
        settings: Settings,
        audit: AuditLogRepository | None = None,
        queue: JobQueue | None = None,
    ) -> None:
        self._receipts = receipts
        self._idem = idempotency
        self._uploads = uploads
        self._settings = settings
        self._audit_repo = audit
        self._queue = queue

    async def create(
        self,
        user_id: str,
        payload: dict,
        idempotency_key: str | None = None,
        ctx: AuditContext | None = None,
    ) -> tuple[Receipt, bool]:
        """Returns (receipt, replayed). ``replayed`` is True for an idempotent hit."""
        request_hash = fingerprint(payload)

        # Fast path: a sequential replay returns the original without re-work.
        if idempotency_key:
            prior = await self._idem.get(user_id, idempotency_key)
            if prior is not None:
                return await self._resolve_replay(user_id, prior, request_hash), True

        # No phantom receipts: the object must really exist in storage.
        info = await self._uploads.verify_object(payload["object_key"])

        receipt = Receipt(
            user_id=user_id,
            object_key=payload["object_key"],
            content_type=info.content_type,
            file_size=info.size,
            merchant=payload.get("merchant"),
            total_minor=payload.get("total_minor"),
            currency=payload.get("currency") or "NGN",
            purchased_at=payload.get("purchased_at"),
            category=payload.get("category"),
            note=payload.get("note"),
            tags=payload.get("tags") or [],
        )

        # Concurrent replay: the unique index serializes the claim.
        if idempotency_key:
            claimed = await self._idem.try_create(
                IdempotencyKey(
                    user_id=user_id,
                    key=idempotency_key,
                    request_hash=request_hash,
                    receipt_id=receipt.id,
                    expires_at=datetime.now(UTC)
                    + timedelta(seconds=self._settings.idempotency_ttl_seconds),
                )
            )
            if not claimed:
                prior = await self._idem.get(user_id, idempotency_key)
                if prior is None:
                    raise ConflictError("Idempotent request is still being processed.")
                return await self._resolve_replay(user_id, prior, request_hash), True

        await self._receipts.create(receipt)
        await self._audit(
            "receipt.created", user_id=user_id, ctx=ctx, receipt_id=receipt.id
        )
        if self._queue is not None:
            job_payload = {
                "user_id": user_id,
                "receipt_id": receipt.id,
                "object_key": receipt.object_key,
            }
            # On-device OCR text (if the client supplied any) rides the job so
            # the worker can try it before reaching for a server engine.
            client_text = (payload.get("client_ocr_text") or "").strip()
            if client_text:
                job_payload["client_ocr_text"] = client_text
                job_payload["client_ocr_confidence"] = payload.get(
                    "client_ocr_confidence"
                )
                job_payload["client_ocr_source"] = payload.get("client_ocr_source")
            await self._queue.enqueue("ocr", job_payload)
        return receipt, False

    async def _resolve_replay(
        self, user_id: str, prior: IdempotencyKey, request_hash: str
    ) -> Receipt:
        if prior.request_hash != request_hash:
            raise ConflictError(
                "Idempotency-Key was reused with a different request body."
            )
        receipt = await self._receipts.get(user_id, prior.receipt_id)
        if receipt is None:
            raise ConflictError("The original request result is no longer available.")
        return receipt

    async def get(self, user_id: str, receipt_id: str) -> Receipt:
        receipt = await self._receipts.get(user_id, receipt_id)
        if receipt is None:
            raise NotFoundError("Receipt not found.")
        return receipt

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int = 0,
        status: str | None = None,
        q: str | None = None,
        category: str | None = None,
        currency: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        min_total: int | None = None,
        max_total: int | None = None,
        sort: str | None = None,
    ) -> ReceiptPage:
        rows = await self._receipts.list(
            user_id,
            limit=limit + 1,
            offset=offset,
            status=status,
            q=q,
            category=category,
            currency=currency,
            date_from=date_from,
            date_to=date_to,
            min_total=min_total,
            max_total=max_total,
            sort=sort,
        )
        return ReceiptPage(items=rows[:limit], has_more=len(rows) > limit)

    async def update(
        self,
        user_id: str,
        receipt_id: str,
        changes: dict,
        ctx: AuditContext | None = None,
    ) -> Receipt:
        if not changes:
            return await self.get(user_id, receipt_id)

        existing = await self._receipts.get(user_id, receipt_id)
        if existing is None:
            raise NotFoundError("Receipt not found.")

        sticky = set(existing.user_overridden_fields) | (
            set(changes) & STICKY_FIELDS
        )
        merged = {**changes, "user_overridden_fields": sorted(sticky)}
        updated = await self._receipts.update(user_id, receipt_id, merged)
        if updated is None:
            raise NotFoundError("Receipt not found.")
        await self._audit(
            "receipt.updated", user_id=user_id, ctx=ctx, receipt_id=receipt_id
        )
        return updated

    async def delete(
        self, user_id: str, receipt_id: str, ctx: AuditContext | None = None
    ) -> None:
        receipt = await self._receipts.soft_delete(user_id, receipt_id)
        if receipt is None:
            raise NotFoundError("Receipt not found.")
        await self._uploads.delete(receipt.object_key)  # purge the stored image
        await self._audit(
            "receipt.deleted", user_id=user_id, ctx=ctx, receipt_id=receipt_id
        )

    async def download_url(self, user_id: str, receipt_id: str) -> str:
        receipt = await self._receipts.get(user_id, receipt_id)
        if receipt is None:
            raise NotFoundError("Receipt not found.")
        return await self._uploads.download_url(receipt.object_key)

    async def reprocess(
        self, user_id: str, receipt_id: str, ctx: AuditContext | None = None
    ) -> Receipt:
        receipt = await self._receipts.get(user_id, receipt_id)
        if receipt is None:
            raise NotFoundError("Receipt not found.")
        updated = await self._receipts.update(
            user_id, receipt_id, {"status": "processing", "ocr_error": None}
        )
        if updated is None:
            raise NotFoundError("Receipt not found.")
        if self._queue is not None:
            await self._queue.enqueue(
                "ocr",
                {
                    "user_id": user_id,
                    "receipt_id": receipt_id,
                    "object_key": receipt.object_key,
                },
            )
        await self._audit(
            "receipt.reprocess_requested",
            user_id=user_id,
            ctx=ctx,
            receipt_id=receipt_id,
        )
        return updated

    async def _audit(
        self,
        event: str,
        *,
        user_id: str,
        ctx: AuditContext | None = None,
        **metadata: object,
    ) -> None:
        if self._audit_repo is None:
            return
        await self._audit_repo.record(
            event=event,
            user_id=user_id,
            ip=ctx.ip if ctx else None,
            user_agent=ctx.user_agent if ctx else None,
            metadata=dict(metadata) or None,
        )
