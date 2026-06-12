"""Refresh-token repository — Mongo access for refresh tokens.

Supports the Day-5 rotation + reuse-detection flow: tokens are looked up by
hash, marked used on rotation, the whole family revoked on reuse, and deleted on
logout. ``delete_for_user`` ends every session at once (used on password reset).
The TTL index (``ttl_expires_at``) reaps expired tokens.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.errors import ConflictError
from app.core.indexes import REFRESH_TOKENS
from app.models.refresh_token import RefreshToken


class RefreshTokenRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[REFRESH_TOKENS]

    @staticmethod
    def _to_doc(token: RefreshToken) -> dict:
        doc = token.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> RefreshToken:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return RefreshToken(**data)

    async def create(self, token: RefreshToken) -> RefreshToken:
        try:
            await self._col.insert_one(self._to_doc(token))
        except DuplicateKeyError as exc:
            raise ConflictError("Refresh token already exists.") from exc
        return token

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        doc = await self._col.find_one({"token_hash": token_hash})
        return self._from_doc(doc) if doc else None

    async def mark_used(self, token_id: str) -> None:
        await self._col.update_one({"_id": token_id}, {"$set": {"used": True}})

    async def revoke_family(self, family_id: str) -> None:
        await self._col.update_many(
            {"family_id": family_id}, {"$set": {"used": True}}
        )

    async def delete_by_hash(self, token_hash: str) -> None:
        await self._col.delete_one({"token_hash": token_hash})

    async def delete_for_user(self, user_id: str) -> None:
        await self._col.delete_many({"user_id": user_id})
