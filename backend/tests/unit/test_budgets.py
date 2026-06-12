"""Pure-layer tests for budgets: status boundaries, scoping, pace
projection, slot conflicts, public mapping. Offline — no Mongo."""

from datetime import UTC, datetime

from app.services import analytics_plus as ap
from app.services import budgets as bs

UTC = UTC
MAY_START, MAY_END = ap.month_bounds("2026-05")
MID_MAY = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)   # 10 elapsed days
AFTER_MAY = datetime(2026, 6, 1, tzinfo=UTC)


def budget(amount=10000, scope="overall", category=None, ccy="EUR", _id="b1"):
    return {
        "_id": _id, "user_id": "u", "scope": scope, "category": category,
        "currency": ccy, "amount_minor": amount, "period": "monthly",
        "created_at": MAY_START, "updated_at": MAY_START, "deleted": False,
    }


def receipts(*pairs, ccy="EUR", category="Food"):
    return ap.prep([
        {
            "_id": f"r{i}", "merchant": "M", "category": category,
            "total_minor": amt, "currency": ccy,
            "purchased_at": datetime(2026, 5, day, 9, 0, tzinfo=UTC),
            "created_at": datetime(2026, 5, day, 9, 0, tzinfo=UTC),
        }
        for i, (day, amt) in enumerate(pairs)
    ])


def one(budgets, rows, now=AFTER_MAY):
    return bs.progress_for(budgets, rows, MAY_START, MAY_END, now)[0]


# ------------------------------- status ------------------------------------

def test_status_boundaries():
    assert bs.status_for(7999, 10000) == "on_track"
    assert bs.status_for(8000, 10000) == "warning"
    assert bs.status_for(9999, 10000) == "warning"
    assert bs.status_for(10000, 10000) == "exceeded"
    assert bs.status_for(12000, 10000) == "exceeded"


# ------------------------------ progress -----------------------------------

def test_overall_budget_scopes_to_its_currency_only():
    rows = receipts((3, 6000)) + receipts((4, 99999), ccy="NGN")
    p = one([budget()], rows)
    assert p["spent_minor"] == 6000
    assert p["pct"] == 60.0
    assert p["status"] == "on_track"
    assert p["receipt_count"] == 1


def test_category_budget_matches_casefolded_and_excludes_others():
    b = budget(scope="category", category="food")
    rows = receipts((3, 5000), category="Food") + receipts((4, 4000), category="Transport")
    p = one([b], rows)
    assert p["spent_minor"] == 5000


def test_exceeded_clamps_remaining_to_zero():
    p = one([budget()], receipts((3, 12000)))
    assert p["status"] == "exceeded"
    assert p["pct"] == 120.0
    assert p["remaining_minor"] == 0


def test_mid_month_pace_projection_flags_overrun():
    # 6,000 spent by day 10 of a 31-day month -> projected 18,600 > 10,000
    p = one([budget()], receipts((3, 6000)), now=MID_MAY)
    assert p["projected_minor"] == 18600
    assert p["pace_exceeds"] is True
    assert p["status"] == "on_track"  # not exceeded YET — that's the point


def test_closed_month_has_no_projection():
    p = one([budget()], receipts((3, 6000)), now=AFTER_MAY)
    assert p["projected_minor"] is None
    assert p["pace_exceeds"] is False


def test_already_exceeded_does_not_double_flag_pace():
    p = one([budget()], receipts((3, 12000)), now=MID_MAY)
    assert p["status"] == "exceeded"
    assert p["pace_exceeds"] is False


def test_progress_sorts_most_consumed_first():
    b1 = budget(amount=10000, _id="b1")
    b2 = budget(amount=10000, scope="category", category="Food", _id="b2")
    rows = receipts((3, 9000), category="Food") + receipts((4, 500), category="Other")
    out = bs.progress_for([b1, b2], rows, MAY_START, MAY_END, AFTER_MAY)
    assert [x["id"] for x in out] == ["b1", "b2"]  # 95% overall vs 90% category


# --------------------------- slot conflicts --------------------------------

def test_conflict_same_slot_casefolded_category():
    existing = [budget(scope="category", category="Food", _id="b1")]
    assert bs.find_conflict(existing, "category", "  FOOD ", "EUR") is not None


def test_no_conflict_across_currency_or_scope():
    existing = [budget(scope="category", category="Food", _id="b1")]
    assert bs.find_conflict(existing, "category", "Food", "NGN") is None
    assert bs.find_conflict(existing, "overall", None, "EUR") is None


def test_conflict_ignores_self_on_patch():
    existing = [budget(scope="category", category="Food", _id="b1")]
    assert bs.find_conflict(existing, "category", "Food", "EUR", ignore_id="b1") is None


def test_slot_of_overall_discards_category():
    assert bs.slot_of("overall", "Food", "eur") == ("overall", None, "EUR")


# ------------------------------- mapping -----------------------------------

def test_public_mapping_renames_id_and_isoformats_dates():
    p = bs.public(budget())
    assert p["id"] == "b1"
    assert "_id" not in p
    assert p["created_at"].startswith("2026-05-01T00:00:00")
