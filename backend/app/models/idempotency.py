"""Idempotency-key record (persistence-agnostic).

One record per (user, Idempotency-Key). ``request_hash`` fingerprints the
original request body so a replay with the *same* key but a *different* body is
rejected as a conflict. A TTL index reaps records once ``expires_at`` passes.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class IdempotencyKey(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    key: str
    request_hash: str
    receipt_id: str
    created_at: datetime = Field(default_factory=_now)
    expires_at: datetime
