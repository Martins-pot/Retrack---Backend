"""Audit-log repository — append-only writes plus a per-user read.

Security-relevant events (logins, refreshes, reuse detection, password resets)
are written here. Entries are never mutated; the trail is read-only after the
fact.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.indexes import AUDIT_LOGS
from app.models.audit_log import AuditLog


class AuditLogRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[AUDIT_LOGS]

    async def record(
        self,
        *,
        event: str,
        user_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        entry = AuditLog(
            event=event,
            user_id=user_id,
            ip=ip,
            user_agent=user_agent,
            metadata=metadata,
        )
        doc = entry.model_dump()
        doc["_id"] = doc.pop("id")
        await self._col.insert_one(doc)

    async def list_for_user(self, user_id: str, limit: int = 50) -> list[AuditLog]:
        cursor = (
            self._col.find({"user_id": user_id})
            .sort("created_at", -1)
            .limit(limit)
        )
        out: list[AuditLog] = []
        async for doc in cursor:
            data = dict(doc)
            data["id"] = data.pop("_id")
            out.append(AuditLog(**data))
        return out
