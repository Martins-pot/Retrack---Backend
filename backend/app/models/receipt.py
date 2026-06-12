"""Receipt domain model (persistence-agnostic).

Money is stored as an integer count of minor units (kobo/cents) — never floats —
alongside an ISO currency. ``user_overridden_fields`` records which fields the
user has hand-edited so a later OCR pass (Days 9-11) never clobbers a human
correction (the "sticky fields" half of the conflict policy). ``version``
increments on every mutation for last-writer-wins sync. Deletes are soft
(``deleted_at``) so the mobile client can reconcile tombstones.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

ReceiptStatus = Literal[
    "uploaded", "processing", "completed", "needs_review", "failed"
]


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class LineItem(BaseModel):
    """One purchased item, best-effort from OCR. Money in minor units."""

    name: str
    qty: float | None = None
    amount_minor: int | None = None


class Receipt(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    object_key: str
    content_type: str | None = None
    file_size: int | None = None
    status: ReceiptStatus = "uploaded"
    merchant: str | None = None
    total_minor: int | None = None
    currency: str = "NGN"
    purchased_at: datetime | None = None
    category: str | None = None
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    tax_minor: int | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    reference: str | None = None
    merchant_address: str | None = None
    ocr_text: str | None = None
    ocr_confidence: float | None = None
    extraction_confidence: float | None = None
    ocr_error: str | None = None
    user_overridden_fields: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    deleted_at: datetime | None = None
