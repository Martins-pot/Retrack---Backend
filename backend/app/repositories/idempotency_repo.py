"""Idempotency-key repository.

The unique index on ``(user_id, key)`` is the serialization point: ``try_create``
returns False (instead of raising) when the key is already claimed, which lets
the service resolve a concurrent replay deterministically.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.indexes import IDEMPOTENCY_KEYS
from app.models.idempotency import IdempotencyKey


class IdempotencyRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[IDEMPOTENCY_KEYS]

    @staticmethod
    def _to_doc(rec: IdempotencyKey) -> dict:
        doc = rec.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> IdempotencyKey:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return IdempotencyKey(**data)

    async def get(self, user_id: str, key: str) -> IdempotencyKey | None:
        doc = await self._col.find_one({"user_id": user_id, "key": key})
        return self._from_doc(doc) if doc else None

    async def try_create(self, rec: IdempotencyKey) -> bool:
        try:
            await self._col.insert_one(self._to_doc(rec))
            return True
        except DuplicateKeyError:
            return False

    async def delete(self, idem_id: str) -> None:
        await self._col.delete_one({"_id": idem_id})
