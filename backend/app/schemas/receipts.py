"""Receipt request/response DTOs."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.receipt import LineItem, ReceiptStatus


class ReceiptCreate(BaseModel):
    model_config = {"extra": "forbid"}

    object_key: str = Field(min_length=1, max_length=512)
    merchant: str | None = Field(default=None, max_length=255)
    total_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    purchased_at: datetime | None = None
    category: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = None
    # On-device OCR (Day 11): raw text the client extracted locally. The
    # worker tries it before any server engine; server stays authoritative
    # (same extraction pipeline either way).
    client_ocr_text: str | None = Field(default=None, max_length=20000)
    client_ocr_confidence: float | None = Field(default=None, ge=0, le=1)
    client_ocr_source: str | None = Field(default=None, max_length=32)


class ReceiptUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    merchant: str | None = Field(default=None, max_length=255)
    total_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    purchased_at: datetime | None = None
    category: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = None
    status: ReceiptStatus | None = None


class ReceiptPublic(BaseModel):
    id: str
    object_key: str
    content_type: str | None
    file_size: int | None
    status: ReceiptStatus
    merchant: str | None
    total_minor: int | None
    currency: str
    purchased_at: datetime | None
    category: str | None
    note: str | None
    tags: list[str]
    tax_minor: int | None = None
    line_items: list[LineItem] = []
    reference: str | None = None
    merchant_address: str | None = None
    ocr_confidence: float | None
    extraction_confidence: float | None
    ocr_error: str | None
    user_overridden_fields: list[str]
    version: int
    created_at: datetime
    updated_at: datetime


class ReceiptListResponse(BaseModel):
    items: list[ReceiptPublic]
    limit: int
    offset: int
    has_more: bool


class DownloadUrlResponse(BaseModel):
    download_url: str
