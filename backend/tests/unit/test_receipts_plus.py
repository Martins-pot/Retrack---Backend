"""Pure-layer tests for receipts_plus: query building, sorting, CSV,
export mapping, duplicate grouping. Offline — no Mongo."""

from datetime import UTC, datetime

from app.services import analytics_plus as ap
from app.services import receipts_plus as rp

UTC = UTC
D1 = datetime(2026, 5, 1, tzinfo=UTC)
D2 = datetime(2026, 6, 1, tzinfo=UTC)


# ------------------------------ build_query --------------------------------

def test_build_query_minimal_scopes_user_and_soft_delete():
    q = rp.build_query("u1")
    assert q == {"user_id": "u1", "deleted": {"$ne": True}, "deleted_at": None}


def test_build_query_q_regex_is_escaped_and_case_insensitive():
    q = rp.build_query("u1", q="C++ Store")
    assert q["merchant"] == {"$regex": re_escape_expected(), "$options": "i"}


def re_escape_expected():
    import re
    return re.escape("C++ Store")


def test_build_query_filters_combine():
    q = rp.build_query(
        "u1", status="completed", category="Food", tag="work",
        min_total=100, max_total=5000,
    )
    assert q["status"] == "completed"
    assert q["category"]["$options"] == "i"
    assert q["category"]["$regex"].startswith("^") and q["category"]["$regex"].endswith("$")
    assert q["tags"] == "work"
    assert q["total_minor"] == {"$gte": 100, "$lte": 5000}


def test_build_query_date_range_keeps_created_at_fallback():
    q = rp.build_query("u1", start=D1, end=D2)
    assert q["$or"] == [
        {"purchased_at": {"$gte": D1, "$lt": D2}},
        {"purchased_at": None, "created_at": {"$gte": D1, "$lt": D2}},
    ]


def test_sort_spec_mappings():
    assert rp.sort_spec("date", "desc") == [("purchased_at", -1), ("created_at", -1)]
    assert rp.sort_spec("date", "asc") == [("purchased_at", 1), ("created_at", 1)]
    assert rp.sort_spec("amount", "desc")[0] == ("total_minor", -1)
    assert rp.sort_spec("merchant", "asc")[0] == ("merchant", 1)


# ------------------------------ export/CSV ---------------------------------

def doc(total=4500, **kw):
    base = {
        "_id": "r1", "merchant": "Tesco", "category": "Food",
        "total_minor": total, "currency": "EUR", "status": "completed",
        "tags": ["work", "lunch"], "note": "client, \"urgent\" meal",
        "tax_minor": 500, "reference": "T-1", "merchant_address": "1 Main St",
        "purchased_at": datetime(2026, 5, 9, 10, 0, tzinfo=UTC),
        "created_at": datetime(2026, 5, 9, 11, 0, tzinfo=UTC),
    }
    base.update(kw)
    return base


def test_human_amount_formatting():
    assert rp.human_amount(4500) == "45.00"
    assert rp.human_amount(-150) == "-1.50"
    assert rp.human_amount(None) == ""


def test_export_record_maps_and_joins_tags():
    rec = rp.export_record(doc())
    assert rec["date"] == "2026-05-09"
    assert rec["amount"] == "45.00"
    assert rec["tags"] == "work;lunch"
    assert rec["amount_minor"] == 4500


def test_export_record_handles_missing_fields():
    rec = rp.export_record(doc(total=None, merchant=None, tags=None, note=None))
    assert rec["amount"] == "" and rec["amount_minor"] is None
    assert rec["merchant"] == "" and rec["tags"] == ""


def test_to_csv_escapes_commas_and_quotes():
    out = rp.to_csv([rp.export_record(doc())])
    lines = out.strip().split("\n")
    assert lines[0].startswith("id,date,merchant,category,amount,currency")
    assert '"client, ""urgent"" meal"' in lines[1]


# ------------------------------ duplicates ---------------------------------

def prepped(_id, day, total, merchant, ccy="EUR"):
    return ap.prep([{
        "_id": _id, "merchant": merchant, "total_minor": total, "currency": ccy,
        "status": "completed",
        "purchased_at": datetime(2026, 5, day, 9, 0, tzinfo=UTC),
        "created_at": datetime(2026, 5, day, 9, 0, tzinfo=UTC),
    }])


def test_duplicates_group_same_day_amount_merchant_variants():
    rows = (
        prepped("a", 9, 4500, "Tesco Express")
        + prepped("b", 9, 4500, "TESCO-EXPRESS")
        + prepped("c", 9, 4500, "Dunnes")
    )
    groups = rp.duplicate_groups(rows)
    assert len(groups) == 1
    g = groups[0]
    assert g["date"] == "2026-05-09" and g["total_minor"] == 4500
    assert [r["id"] for r in g["receipts"]] == ["a", "b"]


def test_duplicates_ignore_different_day_amount_or_currency():
    rows = (
        prepped("a", 9, 4500, "Tesco")
        + prepped("b", 10, 4500, "Tesco")
        + prepped("c", 9, 4600, "Tesco")
        + prepped("d", 9, 4500, "Tesco", ccy="NGN")
    )
    assert rp.duplicate_groups(rows) == []


def test_duplicates_sorted_newest_first_and_exclude_singletons():
    rows = (
        prepped("a", 3, 1000, "Centra") + prepped("b", 3, 1000, "Centra")
        + prepped("c", 20, 2000, "Spar") + prepped("d", 20, 2000, "Spar")
        + prepped("e", 25, 9999, "Solo")
    )
    groups = rp.duplicate_groups(rows)
    assert [g["date"] for g in groups] == ["2026-05-20", "2026-05-03"]
