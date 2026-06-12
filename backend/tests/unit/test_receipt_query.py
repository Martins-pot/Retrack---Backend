"""Unit tests for receipt search-filter and sort builders."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pymongo import ASCENDING, DESCENDING

from app.core.errors import ValidationError
from app.services.receipt_query import build_receipt_filter, parse_sort


def test_filter_always_scopes_owner_and_excludes_deleted():
    f = build_receipt_filter("u1")
    assert f == {"user_id": "u1", "deleted_at": None}


def test_filter_applies_equality_fields():
    f = build_receipt_filter("u1", status="completed", category="food", currency="NGN")
    assert f["status"] == "completed"
    assert f["category"] == "food"
    assert f["currency"] == "NGN"


def test_filter_text_search_is_regex_escaped_over_merchant_and_note():
    f = build_receipt_filter("u1", q="a.b(")
    assert f["$or"][0]["merchant"]["$regex"] == r"a\.b\("
    assert f["$or"][0]["merchant"]["$options"] == "i"
    assert "note" in f["$or"][1]


def test_filter_date_and_total_ranges():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 2, 1, tzinfo=UTC)
    f = build_receipt_filter(
        "u1", date_from=start, date_to=end, min_total=1000, max_total=5000
    )
    assert f["purchased_at"] == {"$gte": start, "$lte": end}
    assert f["total_minor"] == {"$gte": 1000, "$lte": 5000}


def test_filter_partial_ranges():
    f = build_receipt_filter("u1", min_total=1000)
    assert f["total_minor"] == {"$gte": 1000}
    assert "purchased_at" not in f


def test_parse_sort_default_is_newest_first():
    assert parse_sort(None) == [("created_at", DESCENDING), ("_id", DESCENDING)]


def test_parse_sort_ascending_and_descending():
    assert parse_sort("total_minor")[0] == ("total_minor", ASCENDING)
    assert parse_sort("-purchased_at")[0] == ("purchased_at", DESCENDING)


def test_parse_sort_rejects_unknown_field():
    with pytest.raises(ValidationError):
        parse_sort("password")
