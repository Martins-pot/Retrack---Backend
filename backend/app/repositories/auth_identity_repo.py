"""Auth-identity repository — Mongo access for federated identity links.

Uniqueness on (provider, provider_subject) is enforced by the ``uq_provider_subject``
index (created on the VPS via the Day 25 mongosh one-liner, Phase A style);
a race on first link surfaces as a domain ``ConflictError``.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.errors import ConflictError
from app.models.auth_identity import AuthIdentity

AUTH_IDENTITIES = "auth_identities"


class AuthIdentityRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[AUTH_IDENTITIES]

    @staticmethod
    def _to_doc(ident: AuthIdentity) -> dict:
        doc = ident.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> AuthIdentity:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return AuthIdentity(**data)

    async def create(self, ident: AuthIdentity) -> AuthIdentity:
        try:
            await self._col.insert_one(self._to_doc(ident))
        except DuplicateKeyError as exc:
            raise ConflictError("This identity is already linked.") from exc
        return ident

    async def get(self, provider: str, provider_subject: str) -> AuthIdentity | None:
        doc = await self._col.find_one(
            {"provider": provider, "provider_subject": provider_subject}
        )
        return self._from_doc(doc) if doc else None

    async def delete(self, provider: str, provider_subject: str) -> int:
        res = await self._col.delete_many(
            {"provider": provider, "provider_subject": provider_subject}
        )
        return res.deleted_count

    async def list_for_user(self, user_id: str) -> list[AuthIdentity]:
        docs = await self._col.find({"user_id": user_id}).to_list(length=20)
        return [self._from_doc(d) for d in docs]
