"""Persistence for first-party telemetry events."""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.event import AppEvent


class EventRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db["app_events"]

    async def insert_many(self, events: list[AppEvent]) -> int:
        if not events:
            return 0
        result = await self._col.insert_many(
            [e.model_dump() for e in events], ordered=False
        )
        return len(result.inserted_ids)
