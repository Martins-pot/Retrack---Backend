"""Runs analytics aggregation pipelines over the receipts collection."""

from __future__ import annotations

from datetime import datetime

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.indexes import RECEIPTS
from app.services.analytics import (
    build_match,
    by_category_pipeline,
    by_month_pipeline,
    month_label,
    summary_pipeline,
)


class AnalyticsRepository:
    def __init__(self, db: AsyncIOMotorDatabase) -> None:
        self._col = db[RECEIPTS]

    async def summary(
        self,
        user_id: str,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        currency: str | None = None,
    ) -> list[dict]:
        match = build_match(
            user_id, date_from=date_from, date_to=date_to, currency=currency
        )
        rows = [r async for r in self._col.aggregate(summary_pipeline(match))]
        return [
            {"currency": r["_id"], "total_minor": r["total_minor"], "count": r["count"]}
            for r in rows
        ]

    async def by_category(
        self,
        user_id: str,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        currency: str | None = None,
    ) -> list[dict]:
        match = build_match(
            user_id, date_from=date_from, date_to=date_to, currency=currency
        )
        rows = [r async for r in self._col.aggregate(by_category_pipeline(match))]
        return [
            {
                "currency": r["_id"]["currency"],
                "category": r["_id"]["category"],
                "total_minor": r["total_minor"],
                "count": r["count"],
            }
            for r in rows
        ]

    async def by_month(
        self,
        user_id: str,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        currency: str | None = None,
    ) -> list[dict]:
        match = build_match(
            user_id, date_from=date_from, date_to=date_to, currency=currency
        )
        rows = [r async for r in self._col.aggregate(by_month_pipeline(match))]
        return [
            {
                "month": month_label(r["_id"]["year"], r["_id"]["month"]),
                "currency": r["_id"]["currency"],
                "total_minor": r["total_minor"],
                "count": r["count"],
            }
            for r in rows
        ]
