"""Account profile, data-export, and deletion response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.schemas.receipts import ReceiptPublic


class UserProfile(BaseModel):
    id: str
    email: str
    email_verified: bool
    home_currency: str
    opt_ins: dict[str, bool]
    created_at: datetime
    updated_at: datetime


class AccountExportResponse(BaseModel):
    exported_at: datetime
    user: UserProfile
    receipts: list[ReceiptPublic]


class AccountDeletionResponse(BaseModel):
    deleted: dict[str, int]
