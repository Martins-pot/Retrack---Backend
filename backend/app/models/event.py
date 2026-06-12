"""First-party app telemetry event."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field


class AppEvent(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    user_id: str
    name: str
    props: dict = Field(default_factory=dict)
    client_ts: datetime | None = None
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
