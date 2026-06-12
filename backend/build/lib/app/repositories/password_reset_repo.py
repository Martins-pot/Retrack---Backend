"""Password-reset repository — Mongo access for single-use reset tokens."""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.errors import ConflictError
from app.core.indexes import PASSWORD_RESETS
from app.models.password_reset import PasswordResetToken


class PasswordResetRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[PASSWORD_RESETS]

    @staticmethod
    def _to_doc(token: PasswordResetToken) -> dict:
        doc = token.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> PasswordResetToken:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return PasswordResetToken(**data)

    async def create(self, token: PasswordResetToken) -> PasswordResetToken:
        try:
            await self._col.insert_one(self._to_doc(token))
        except DuplicateKeyError as exc:
            raise ConflictError("Reset token already exists.") from exc
        return token

    async def get_by_hash(self, token_hash: str) -> PasswordResetToken | None:
        doc = await self._col.find_one({"token_hash": token_hash})
        return self._from_doc(doc) if doc else None

    async def mark_used(self, token_id: str) -> None:
        await self._col.update_one({"_id": token_id}, {"$set": {"used": True}})

    async def delete_for_user(self, user_id: str) -> None:
        await self._col.delete_many({"user_id": user_id})
