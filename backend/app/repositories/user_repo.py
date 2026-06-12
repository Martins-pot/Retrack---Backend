"""User repository — the only place that speaks Mongo for users.

Returns domain ``User`` objects; callers never see BSON. Email uniqueness is
enforced by the ``uq_email`` index; a violation surfaces as a domain
``ConflictError`` rather than a raw driver exception.
"""

from __future__ import annotations

from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.errors import ConflictError
from app.core.indexes import USERS
from app.models.user import User


class UserRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[USERS]

    @staticmethod
    def _to_doc(user: User) -> dict:
        doc = user.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> User:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return User(**data)

    async def create(self, user: User) -> User:
        try:
            await self._col.insert_one(self._to_doc(user))
        except DuplicateKeyError as exc:
            raise ConflictError("A user with this email already exists.") from exc
        return user

    async def get_by_id(self, user_id: str) -> User | None:
        doc = await self._col.find_one({"_id": user_id})
        return self._from_doc(doc) if doc else None

    async def get_by_email(self, email: str) -> User | None:
        doc = await self._col.find_one({"email": email.strip().lower()})
        return self._from_doc(doc) if doc else None

    async def set_email_verified(self, user_id: str) -> None:
        await self._col.update_one(
            {"_id": user_id},
            {"$set": {"email_verified": True, "updated_at": datetime.now(UTC)}},
        )

    async def set_password(self, user_id: str, password_hash: str) -> None:
        await self._col.update_one(
            {"_id": user_id},
            {"$set": {"password_hash": password_hash, "updated_at": datetime.now(UTC)}},
        )

    async def bump_token_version(self, user_id: str) -> None:
        """Invalidate every outstanding access token for this user at once."""
        await self._col.update_one(
            {"_id": user_id},
            {"$inc": {"token_version": 1}, "$set": {"updated_at": datetime.now(UTC)}},
        )

    async def set_plan(
        self,
        user_id: str,
        *,
        plan: str,
        expires_at: datetime | None,
        source: str | None,
    ) -> None:
        """Maintain the denormalized entitlement projection (billing vertical)."""
        await self._col.update_one(
            {"_id": user_id},
            {
                "$set": {
                    "plan": plan,
                    "plan_expires_at": expires_at,
                    "plan_source": source,
                    "updated_at": datetime.now(UTC),
                }
            },
        )
