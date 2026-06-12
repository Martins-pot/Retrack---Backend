"""Receipt repository — Mongo access, always scoped to the owning user.

Every read and write is filtered by ``user_id`` so one user can never see or
mutate another's receipts; ownership is enforced here, not left to callers.
Soft-deleted receipts (``deleted_at`` set) are excluded from all active queries.
"""

from __future__ import annotations

from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.indexes import RECEIPTS
from app.models.receipt import Receipt
from app.services.receipt_query import build_receipt_filter, parse_sort


class ReceiptRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[RECEIPTS]

    @staticmethod
    def _to_doc(receipt: Receipt) -> dict:
        doc = receipt.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> Receipt:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return Receipt(**data)

    async def create(self, receipt: Receipt) -> Receipt:
        await self._col.insert_one(self._to_doc(receipt))
        return receipt

    async def get(self, user_id: str, receipt_id: str) -> Receipt | None:
        doc = await self._col.find_one(
            {"_id": receipt_id, "user_id": user_id, "deleted_at": None}
        )
        return self._from_doc(doc) if doc else None

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int = 0,
        status: str | None = None,
        q: str | None = None,
        category: str | None = None,
        currency: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        min_total: int | None = None,
        max_total: int | None = None,
        sort: str | None = None,
    ) -> list[Receipt]:
        query = build_receipt_filter(
            user_id,
            status=status,
            q=q,
            category=category,
            currency=currency,
            date_from=date_from,
            date_to=date_to,
            min_total=min_total,
            max_total=max_total,
        )
        cursor = (
            self._col.find(query).sort(parse_sort(sort)).skip(offset).limit(limit)
        )
        return [self._from_doc(doc) async for doc in cursor]

    async def update(
        self, user_id: str, receipt_id: str, changes: dict
    ) -> Receipt | None:
        doc = await self._col.find_one_and_update(
            {"_id": receipt_id, "user_id": user_id, "deleted_at": None},
            {"$set": {**changes, "updated_at": datetime.now(UTC)}, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        return self._from_doc(doc) if doc else None

    async def soft_delete(self, user_id: str, receipt_id: str) -> Receipt | None:
        now = datetime.now(UTC)
        doc = await self._col.find_one_and_update(
            {"_id": receipt_id, "user_id": user_id, "deleted_at": None},
            {"$set": {"deleted_at": now, "updated_at": now}, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        return self._from_doc(doc) if doc else None
