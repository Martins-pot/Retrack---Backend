"""Pure-layer tests for analytics_plus: bucketing, rollups, every insight
type, recurring classification. Offline — no Mongo, no fixtures."""

from datetime import UTC, datetime

from app.services import analytics_plus as ap

UTC = UTC


def raw(day, total, ccy="EUR", merchant="Tesco", category="Food", month="2026-05", _id=None):
    return {
        "_id": _id or f"id-{month}-{day}-{total}",
        "merchant": merchant,
        "category": category,
        "total_minor": total,
        "currency": ccy,
        "purchased_at": datetime(int(month[:4]), int(month[5:7]), day, 10, 0, tzinfo=UTC),
        "created_at": datetime(int(month[:4]), int(month[5:7]), day, 11, 0, tzinfo=UTC),
    }


def rows(*specs, **kw):
    return ap.prep([raw(*s, **kw) for s in specs])


MAY = "2026-05"
MAY_START, MAY_END = ap.month_bounds(MAY)
MAY_FULL_NOW = datetime(2026, 6, 1, tzinfo=UTC)


# ------------------------------ time helpers ------------------------------

def test_month_bounds_and_prev_month_year_rollover():
    s, e = ap.month_bounds("2026-12")
    assert s == datetime(2026, 12, 1, tzinfo=UTC)
    assert e == datetime(2027, 1, 1, tzinfo=UTC)
    assert ap.prev_month("2026-01") == "2025-12"
    assert ap.prev_month("2026-06") == "2026-05"


def test_prep_skips_null_totals_and_falls_back_to_created_at():
    no_total = dict(raw(3, 100), total_minor=None)
    no_purchase = dict(raw(4, 200), purchased_at=None)
    out = ap.prep([no_total, no_purchase])
    assert len(out) == 1
    assert out[0]["_day"] == "2026-05-04"  # created_at fallback


def test_primary_currency_by_count_then_total():
    rs = rows((1, 100), (2, 100)) + ap.prep([raw(3, 99999, ccy="NGN")])
    assert ap.primary_currency(rs) == "EUR"
    assert ap.primary_currency([]) is None


def test_fmt_minor_grouping_and_negative():
    assert ap.fmt_minor(8800000, "VND") == "VND 88,000.00"
    assert ap.fmt_minor(-150, "EUR") == "-EUR 1.50"


# ------------------------------- aggregates -------------------------------

def test_totals_and_avg_daily_partial_month():
    rs = rows((1, 4000), (5, 6000))
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)  # 10 days elapsed
    assert ap.totals(rs) == {"total_minor": 10000, "count": 2}
    assert ap.avg_daily_minor(rs, MAY_START, MAY_END, now) == 1000


def test_avg_daily_full_month_uses_month_length():
    rs = rows((1, 31000))
    assert ap.avg_daily_minor(rs, MAY_START, MAY_END, MAY_FULL_NOW) == 1000


def test_top_by_shares_and_uncategorized_bucket():
    rs = ap.prep([
        raw(1, 7500, merchant="Tesco", category="Food"),
        raw(2, 2500, merchant="Dunnes", category=None),
    ])
    cats = ap.top_by(rs, "category")
    assert cats[0] == {"category": "Food", "total_minor": 7500, "count": 1, "share_pct": 75.0}
    assert cats[1]["category"] == "(uncategorized)"


def test_largest_returns_receipt_reference():
    rs = rows((1, 100)) + ap.prep([raw(9, 9000, merchant="Apple")])
    top = ap.largest(rs)
    assert top["merchant"] == "Apple"
    assert top["total_minor"] == 9000
    assert top["date"] == "2026-05-09"
    assert ap.largest([]) is None


def test_day_extremes():
    rs = rows((1, 100), (1, 200), (7, 50))
    hi, lo = ap.day_extremes(rs)
    assert hi == {"date": "2026-05-01", "total_minor": 300}
    assert lo == {"date": "2026-05-07", "total_minor": 50}


def test_no_spend_days_counts_remaining_days_only_to_now():
    rs = rows((1, 100), (2, 100))
    now = datetime(2026, 5, 5, 12, 0, tzinfo=UTC)
    assert ap.no_spend_days(rs, MAY_START, MAY_END, now) == 3  # 3rd, 4th, 5th
    assert ap.no_spend_days(rs, MAY_START, MAY_END, MAY_FULL_NOW) == 29


# ------------------------------- time series ------------------------------

def test_series_day_zero_fills_every_day():
    rs = rows((1, 100), (3, 300))
    s = ap.series(rs, "day", MAY_START, MAY_END)
    assert len(s) == 31
    assert s[0] == {"bucket": "2026-05-01", "total_minor": 100, "count": 1}
    assert s[1] == {"bucket": "2026-05-02", "total_minor": 0, "count": 0}
    assert s[2]["total_minor"] == 300


def test_series_week_buckets_align_to_monday():
    rs = rows((5, 500))  # 2026-05-05 is a Tuesday
    s = ap.series(rs, "week", MAY_START, MAY_END)
    hit = [b for b in s if b["total_minor"] == 500]
    assert hit and hit[0]["bucket"] == "2026-05-04"  # that week's Monday


def test_series_month_buckets():
    april = ap.prep([raw(10, 400, month="2026-04")])
    may = rows((10, 600))
    start, _ = ap.month_bounds("2026-04")
    s = ap.series(april + may, "month", start, MAY_END)
    assert s == [
        {"bucket": "2026-04", "total_minor": 400, "count": 1},
        {"bucket": "2026-05", "total_minor": 600, "count": 1},
    ]


# --------------------------------- insights -------------------------------

def april(*specs, **kw):
    kw.setdefault("month", "2026-04")
    return [raw(*s, **kw) for s in specs]


def prev_baseline(total_each=1000, merchant="Tesco", category="Food"):
    """Five April receipts — enough history to unlock MoM insights."""
    return ap.prep(
        april(
            (2, total_each), (6, total_each), (11, total_each),
            (17, total_each), (23, total_each),
            merchant=merchant, category=category,
        )
    )


def get(ins, type_):
    return next((i for i in ins if i["type"] == type_), None)


def run_insights(cur, prev, recurring_items=None):
    return ap.insights(cur, prev, MAY, "EUR", MAY_START, MAY_END, MAY_FULL_NOW, recurring_items)


def test_insight_total_mom_up_with_severity():
    cur = rows((1, 3000), (2, 3000), (3, 4000))  # 10,000 vs 5,000
    ins = get(run_insights(cur, prev_baseline()), "total_mom")
    assert ins is not None
    assert "up 100%" in ins["title"]
    assert ins["severity"] == "warning"
    assert ins["delta_pct"] == 100.0


def test_insight_total_mom_suppressed_with_thin_history():
    prev = ap.prep(april((2, 1000), (6, 1000)))  # only 2 receipts
    assert get(run_insights(rows((1, 9000)), prev), "total_mom") is None


def test_insight_largest_category_share():
    cur = ap.prep([
        raw(1, 6000, merchant="Tesco", category="Food"),
        raw(2, 2000, merchant="Vue", category="Entertainment"),
        raw(3, 2000, merchant="Bus", category="Transport"),
    ])
    ins = get(run_insights(cur, []), "largest_category")
    assert ins is not None and "Food" in ins["title"] and "(60%)" in ins["title"]


def test_insight_category_movers():
    cur = ap.prep([
        raw(1, 8000, merchant="Tesco", category="Food"),
        raw(2, 500, merchant="Vue", category="Entertainment"),
    ])
    prev = ap.prep([
        raw(2, 1000, merchant="Tesco", category="Food", month="2026-04"),
        raw(6, 1000, merchant="Tesco", category="Food", month="2026-04"),
        raw(11, 1000, merchant="Tesco", category="Food", month="2026-04"),
        raw(17, 3000, merchant="Vue", category="Entertainment", month="2026-04"),
        raw(23, 3000, merchant="Vue", category="Entertainment", month="2026-04"),
    ])
    ins = run_insights(cur, prev)
    up, down = get(ins, "category_up"), get(ins, "category_down")
    assert up is not None and "Food" in up["title"] and up["severity"] == "warning"
    assert down is not None and "Entertainment" in down["title"]
    assert down["severity"] == "positive"


def test_insight_top_merchant_and_new_merchant():
    cur = ap.prep([
        raw(1, 5000, merchant="Ikea", category="Home"),
        raw(2, 1000, merchant="Tesco", category="Food"),
    ])
    ins = run_insights(cur, prev_baseline())
    top = get(ins, "top_merchant")
    new = get(ins, "new_merchant")
    assert top is not None and "Ikea" in top["title"]
    assert new is not None and "Ikea" in new["title"]


def test_insight_avg_receipt_change():
    cur = rows((1, 2000), (2, 2000))  # avg 2000 vs prev avg 1000
    ins = get(run_insights(cur, prev_baseline()), "avg_receipt")
    assert ins is not None and "up 100%" in ins["title"]


def test_insight_no_spend_days_positive():
    cur = rows((1, 100), (2, 100), (3, 100))
    ins = get(run_insights(cur, []), "no_spend_days")
    assert ins is not None and ins["title"].startswith("28 no-spend days")
    assert ins["severity"] == "positive"


def test_insight_recurring_total_uses_monthly_items_in_currency():
    rec = [
        {"merchant": "Netflix", "cadence": "monthly", "avg_amount_minor": 1500,
         "currency": "EUR", "occurrences": 4},
        {"merchant": "Gym", "cadence": "weekly", "avg_amount_minor": 9999,
         "currency": "EUR", "occurrences": 8},
        {"merchant": "DSTV", "cadence": "monthly", "avg_amount_minor": 7000,
         "currency": "NGN", "occurrences": 4},
    ]
    ins = get(run_insights(rows((1, 100)), [], rec), "recurring_total")
    assert ins is not None and "EUR 15.00" in ins["title"]


# -------------------------------- recurring -------------------------------

NOW = datetime(2026, 6, 6, tzinfo=UTC)


def dated(merchant, amount, *dates, ccy="EUR"):
    return ap.prep([
        {
            "_id": f"{merchant}-{d}",
            "merchant": merchant,
            "total_minor": amount,
            "currency": ccy,
            "purchased_at": datetime.fromisoformat(d + "T09:00:00+00:00"),
            "created_at": datetime.fromisoformat(d + "T09:00:00+00:00"),
        }
        for d in dates
    ])


def test_recurring_monthly_clean_subscription():
    rs = dated("Netflix", 1599, "2026-02-05", "2026-03-07", "2026-04-06", "2026-05-06")
    items = ap.recurring(rs, NOW)
    assert len(items) == 1
    it = items[0]
    assert it["cadence"] == "monthly"
    assert it["merchant"] == "Netflix"
    assert it["avg_amount_minor"] == 1599
    assert it["occurrences"] == 4
    assert it["confidence"] >= 0.9
    assert it["next_expected"] == "2026-06-05"


def test_recurring_weekly():
    rs = dated("Centra", 800, "2026-05-05", "2026-05-12", "2026-05-19", "2026-05-26")
    items = ap.recurring(rs, NOW)
    assert items and items[0]["cadence"] == "weekly"


def test_recurring_irregular_only_when_amount_stable():
    rs = dated("Pharmacy", 2500, "2026-03-01", "2026-03-13", "2026-04-27", "2026-05-17")
    items = ap.recurring(rs, NOW)
    assert items and items[0]["cadence"] == "irregular"


def test_recurring_excludes_unstable_amounts():
    rs = dated("Random Shop", 0, "2026-03-05", "2026-04-04", "2026-05-04")
    for r, amt in zip(rs, (1000, 3000, 9000), strict=True):
        r["total_minor"] = amt
    assert ap.recurring(rs, NOW) == []


def test_recurring_excludes_too_few_occurrences():
    rs = dated("Once Or Twice", 1000, "2026-04-01", "2026-05-01")
    assert ap.recurring(rs, NOW) == []


def test_recurring_groups_merchant_name_variants():
    rs = dated("Spotify AB", 999, "2026-03-03", "2026-04-02") + dated(
        "SPOTIFY-AB", 999, "2026-05-03"
    )
    items = ap.recurring(rs, NOW)
    assert len(items) == 1 and items[0]["occurrences"] == 3
