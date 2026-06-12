"""Federated identity link (persistence-agnostic).

One row per (provider, provider_subject); a user may hold several (Google and
Apple on the same account). The provider's stable ``sub`` claim is the join
key — emails can change at the provider, subjects cannot.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class AuthIdentity(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    provider: str            # "google" | "apple"
    provider_subject: str    # the provider's stable `sub`
    email_at_link: str | None = None
    created_at: datetime = Field(default_factory=_now)
