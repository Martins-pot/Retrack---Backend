"""Pure builders for receipt search filters and sort order.

Kept free of Mongo I/O so the filter/sort translation can be unit-tested
directly. ``build_receipt_filter`` always scopes to the owner and excludes
soft-deleted rows; ``parse_sort`` whitelists sortable fields to avoid arbitrary
sort injection.
"""

from __future__ import annotations

import re
from datetime import datetime

from pymongo import ASCENDING, DESCENDING

from app.core.errors import ValidationError

SORTABLE_FIELDS = {"created_at", "purchased_at", "total_minor", "merchant"}


def build_receipt_filter(
    user_id: str,
    *,
    status: str | None = None,
    q: str | None = None,
    category: str | None = None,
    currency: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    min_total: int | None = None,
    max_total: int | None = None,
) -> dict:
    query: dict = {"user_id": user_id, "deleted_at": None}
    if status:
        query["status"] = status
    if category:
        query["category"] = category
    if currency:
        query["currency"] = currency
    if q:
        pattern = re.escape(q)
        query["$or"] = [
            {"merchant": {"$regex": pattern, "$options": "i"}},
            {"note": {"$regex": pattern, "$options": "i"}},
        ]
    date_range: dict = {}
    if date_from is not None:
        date_range["$gte"] = date_from
    if date_to is not None:
        date_range["$lte"] = date_to
    if date_range:
        query["purchased_at"] = date_range
    total_range: dict = {}
    if min_total is not None:
        total_range["$gte"] = min_total
    if max_total is not None:
        total_range["$lte"] = max_total
    if total_range:
        query["total_minor"] = total_range
    return query


def parse_sort(sort: str | None) -> list[tuple[str, int]]:
    if not sort:
        return [("created_at", DESCENDING), ("_id", DESCENDING)]
    field = sort.lstrip("-")
    if field not in SORTABLE_FIELDS:
        raise ValidationError(f"Cannot sort by {field!r}.")
    direction = DESCENDING if sort.startswith("-") else ASCENDING
    return [(field, direction), ("_id", DESCENDING)]
