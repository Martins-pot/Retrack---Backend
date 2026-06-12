"""Pure builders for spend-analytics aggregation pipelines.

No Mongo I/O: each function returns a pipeline (list of stages) so the shapes can
be reasoned about and unit-tested. All analytics consider only non-deleted
receipts that carry a total (``total_minor`` present). Totals are grouped *per
currency* because amounts in different currencies must never be summed together.
"""

from __future__ import annotations

from datetime import datetime


def build_match(
    user_id: str,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    currency: str | None = None,
) -> dict:
    match: dict = {
        "user_id": user_id,
        "deleted_at": None,
        "total_minor": {"$ne": None},
    }
    if currency:
        match["currency"] = currency
    date_range: dict = {}
    if date_from is not None:
        date_range["$gte"] = date_from
    if date_to is not None:
        date_range["$lte"] = date_to
    if date_range:
        match["purchased_at"] = date_range
    return match


def summary_pipeline(match: dict) -> list[dict]:
    return [
        {"$match": match},
        {
            "$group": {
                "_id": "$currency",
                "total_minor": {"$sum": "$total_minor"},
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"total_minor": -1}},
    ]


def by_category_pipeline(match: dict) -> list[dict]:
    return [
        {"$match": match},
        {
            "$group": {
                "_id": {"currency": "$currency", "category": "$category"},
                "total_minor": {"$sum": "$total_minor"},
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"total_minor": -1}},
    ]


def by_month_pipeline(match: dict) -> list[dict]:
    month_match = dict(match)
    month_match.setdefault("purchased_at", {"$ne": None})
    return [
        {"$match": month_match},
        {
            "$group": {
                "_id": {
                    "year": {"$year": "$purchased_at"},
                    "month": {"$month": "$purchased_at"},
                    "currency": "$currency",
                },
                "total_minor": {"$sum": "$total_minor"},
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"_id.year": 1, "_id.month": 1}},
    ]


def month_label(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"
