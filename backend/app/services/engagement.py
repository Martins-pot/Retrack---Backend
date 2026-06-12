"""Weekly engagement streak.

A week "counts" when the user created at least one live receipt in it
(same liveness filter as the entitlements quota counter). The streak is
the number of consecutive ISO weeks counting backwards; the CURRENT week
having no receipt yet doesn't break it — it reports active_this_week=false
so the client can nudge ("scan to keep your N-week streak").
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

from motor.motor_asyncio import AsyncIOMotorDatabase


def _prev_iso_week(year: int, week: int) -> tuple[int, int]:
    d = date.fromisocalendar(year, week, 1) - timedelta(weeks=1)
    iso = d.isocalendar()
    return iso[0], iso[1]


def streak_from_weeks(weeks: set[tuple[int, int]], today: date) -> dict:
    """Pure streak walk — fully unit-testable without Mongo."""
    iso = today.isocalendar()
    current = (iso[0], iso[1])
    active = current in weeks
    cursor = current if active else _prev_iso_week(*current)
    streak = 0
    while cursor in weeks:
        streak += 1
        cursor = _prev_iso_week(*cursor)
    return {"weeks": streak, "active_this_week": active}


class EngagementService:
    """db arrives as a CALLABLE resolved per request (Day 26 lesson:
    eager db.get_db() at construction breaks dependency-overridden tests)."""

    def __init__(self, get_db: Callable[[], AsyncIOMotorDatabase]) -> None:
        self._get_db = get_db

    async def _receipt_weeks(self, user_id: str) -> set[tuple[int, int]]:
        pipeline = [
            {
                "$match": {
                    "user_id": user_id,
                    "deleted": {"$ne": True},
                    "deleted_at": None,
                    "created_at": {"$ne": None},
                }
            },
            {
                "$group": {
                    "_id": {
                        "y": {"$isoWeekYear": "$created_at"},
                        "w": {"$isoWeek": "$created_at"},
                    }
                }
            },
        ]
        weeks: set[tuple[int, int]] = set()
        async for doc in self._get_db()["receipts"].aggregate(pipeline):
            weeks.add((int(doc["_id"]["y"]), int(doc["_id"]["w"])))
        return weeks

    async def weekly_streak(self, user_id: str) -> dict:
        weeks = await self._receipt_weeks(user_id)
        return streak_from_weeks(weeks, date.today())
