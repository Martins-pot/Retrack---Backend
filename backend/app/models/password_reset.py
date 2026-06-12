"""Password-reset token domain model (persistence-agnostic).

Reset tokens are opaque, high-entropy strings stored only as SHA-256 hashes —
never in plaintext. They are single-use (``used``) and short-lived (a TTL index
reaps them once ``expires_at`` passes).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class PasswordResetToken(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    token_hash: str
    used: bool = False
    expires_at: datetime
    created_at: datetime = Field(default_factory=_now)
