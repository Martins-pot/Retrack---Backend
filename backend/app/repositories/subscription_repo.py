"""Subscription repository — Mongo access for store subscriptions.

The ``uq_platform_store_id`` unique index (Day 27 mongosh one-liner) backs the
cross-account replay guard; a race surfaces as a domain ``ConflictError``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.errors import ConflictError
from app.models.subscription import Subscription

SUBSCRIPTIONS = "subscriptions"


class SubscriptionRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[SUBSCRIPTIONS]

    @staticmethod
    def _to_doc(sub: Subscription) -> dict:
        doc = sub.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> Subscription:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return Subscription(**data)

    async def create(self, sub: Subscription) -> Subscription:
        try:
            await self._col.insert_one(self._to_doc(sub))
        except DuplicateKeyError as exc:
            raise ConflictError(
                "This subscription is already linked to an account."
            ) from exc
        return sub

    async def get_by_store_id(
        self, platform: str, store_subscription_id: str
    ) -> Subscription | None:
        doc = await self._col.find_one(
            {"platform": platform, "store_subscription_id": store_subscription_id}
        )
        return self._from_doc(doc) if doc else None

    async def update_state(
        self,
        sub_id: str,
        *,
        status: str,
        expires_at: datetime | None,
        product_id: str | None = None,
    ) -> None:
        changes: dict = {
            "status": status,
            "expires_at": expires_at,
            "last_verified_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
        if product_id:
            changes["product_id"] = product_id
        await self._col.update_one({"_id": sub_id}, {"$set": changes})

    async def latest_for_user(
        self, user_id: str, platform: str | None = None
    ) -> Subscription | None:
        query: dict = {"user_id": user_id}
        if platform:
            query["platform"] = platform
        doc = await self._col.find_one(query, sort=[("updated_at", -1)])
        return self._from_doc(doc) if doc else None
