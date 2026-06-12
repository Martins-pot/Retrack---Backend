"""User domain model (persistence-agnostic)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class User(BaseModel):
    id: str = Field(default_factory=_new_id)
    email: str
    password_hash: str
    email_verified: bool = False
    token_version: int = 0
    home_currency: str = "NGN"
    opt_ins: dict[str, bool] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, v: str) -> str:
        return v.strip().lower()
