"""Refresh-token domain model (persistence-agnostic)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class RefreshToken(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    token_hash: str
    jti: str = Field(default_factory=_new_id)
    family_id: str = Field(default_factory=_new_id)
    used: bool = False
    device: str | None = None
    expires_at: datetime
    created_at: datetime = Field(default_factory=_now)
