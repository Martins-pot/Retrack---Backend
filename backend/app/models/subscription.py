"""Store subscription record (persistence-agnostic).

One row per store subscription. ``store_subscription_id`` is the durable store
key — Google: the purchase token; Apple: ``originalTransactionId``. Uniqueness
on (platform, store_subscription_id) is the cross-account replay guard's
backstop: a token can only ever be bound to one user.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class Subscription(BaseModel):
    id: str = Field(default_factory=_new_id)
    user_id: str
    platform: str                 # "google" | "apple"
    store_subscription_id: str    # purchase token / originalTransactionId
    product_id: str = ""
    status: str = "active"        # "active" | "expired" | "revoked"
    expires_at: datetime | None = None
    last_verified_at: datetime = Field(default_factory=_now)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
