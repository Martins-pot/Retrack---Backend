"""Receipt request/response DTOs."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.receipt import ReceiptStatus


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
