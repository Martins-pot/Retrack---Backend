"""Account-level data operations that span collections (export support, purge).

Deletion is a cross-collection concern, so it lives in its own repository rather
than being smeared across the per-entity repos. ``purge_user`` removes every
trace of a user; jobs are matched on ``payload.user_id`` since that is where the
owner is recorded.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.indexes import (
    AUDIT_LOGS,
    IDEMPOTENCY_KEYS,
    JOBS,
    PASSWORD_RESETS,
    RECEIPTS,
    REFRESH_TOKENS,
    USERS,
)


class AccountRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._db = db

    async def collect_object_keys(self, user_id: str) -> list[str]:
        keys: list[str] = []
        cursor = self._db[RECEIPTS].find({"user_id": user_id}, {"object_key": 1})
        async for doc in cursor:
            if doc.get("object_key"):
                keys.append(doc["object_key"])
        return keys

    async def purge_user(self, user_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        by_user = [
            RECEIPTS,
            REFRESH_TOKENS,
            PASSWORD_RESETS,
            IDEMPOTENCY_KEYS,
            AUDIT_LOGS,
            # federated links, billing, telemetry, budgets — all keyed by
            # user_id. Leaving auth_identities behind orphans the (provider,
            # subject) row and 409s the next federated sign-in.
            "auth_identities",
            "subscriptions",
            "app_events",
            "budgets",
        ]
        for coll in by_user:
            res = await self._db[coll].delete_many({"user_id": user_id})
            counts[coll] = res.deleted_count
        jobs = await self._db[JOBS].delete_many({"payload.user_id": user_id})
        counts[JOBS] = jobs.deleted_count
        user = await self._db[USERS].delete_one({"_id": user_id})
        counts[USERS] = user.deleted_count
        return counts
