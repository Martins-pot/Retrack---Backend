"""Background job model (persistence-agnostic).

A job is claimed under a lease: a worker that crashes mid-job leaves a
``processing`` row whose ``locked_until`` eventually lapses, making it
re-claimable (at-least-once delivery). ``attempts`` drives retry/backoff and the
move to ``failed`` (dead-letter) once ``max_attempts`` is hit.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

JobStatus = Literal["queued", "processing", "done", "failed"]


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class Job(BaseModel):
    id: str = Field(default_factory=_new_id)
    type: str
    payload: dict
    status: JobStatus = "queued"
    attempts: int = 0
    max_attempts: int = 5
    available_at: datetime = Field(default_factory=_now)
    locked_until: datetime | None = None
    last_error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
