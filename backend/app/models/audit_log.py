"""Audit-log domain model — an append-only trail of security-relevant events."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class AuditLog(BaseModel):
    id: str = Field(default_factory=_new_id)
    event: str
    user_id: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    metadata: dict | None = None
    created_at: datetime = Field(default_factory=_now)
