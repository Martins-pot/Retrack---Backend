"""Analytics+ (Day 13): dashboard, trends, insights, recurring, monthly report.

Design notes:
- Money is ALWAYS integer minor units; aggregates group per currency, never FX.
- Fetch-then-compute on purpose: at personal-tracker volumes one projected
  find() is faster to get right than a pipeline per question, and it makes
  every calculation a pure function over list[dict] — fully unit-testable.
- Soft-delete filter tolerates both conventions ({deleted: bool} and
  {deleted_at: datetime|None}); date basis is purchased_at with created_at
  as fallback (OCR may not find a date).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import mean, median, pstdev
from typing import Any

Row = dict[str, Any]

DEFAULT_CURRENCY = "USD"
INSIGHT_MIN_PREV_RECEIPTS = 5
RECURRING_WINDOW_DAYS = 180
RECURRING_MIN_OCCURRENCES = 3
ONE_DAY = timedelta(days=1)

_PROJ = {
    "merchant": 1,
    "category": 1,
    "total_minor": 1,
    "currency": 1,
    "purchased_at": 1,
    "created_at": 1,
    "status": 1,
}

_UNSET = {"merchant": "(unknown)", "category": "(uncategorized)"}


# ----------------------------- time helpers -------------------------------

def utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def floor_day(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def month_bounds(month: str) -> tuple[datetime, datetime]:
    y, m = int(month[:4]), int(month[5:7])
    start = datetime(y, m, 1, tzinfo=UTC)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return start, datetime(ny, nm, 1, tzinfo=UTC)


def prev_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{py:04d}-{pm:02d}"


def days_elapsed(start: datetime, end: datetime, now: datetime) -> int:
    if now >= end:
        return max(1, (end - start).days)
    return max(1, (now.date() - start.date()).days + 1)


def default_range(granularity: str, now: datetime) -> tuple[datetime, datetime]:
    end = floor_day(now) + ONE_DAY
    if granularity == "day":
        return end - timedelta(days=30), end
    if granularity == "week":
        monday = floor_day(now) - timedelta(days=now.weekday())
        return monday - timedelta(weeks=11), end
    if granularity == "month":
        y, m = now.year, now.month - 11
        y += (m - 1) // 12
        m = (m - 1) % 12 + 1
        return datetime(y, m, 1, tzinfo=UTC), end
    return datetime(now.year - 4, 1, 1, tzinfo=UTC), end


def eff_date(row: Row) -> datetime | None:
    raw = row.get("purchased_at") or row.get("created_at")
    return utc(raw) if raw else None


# ------------------------------- row prep ---------------------------------

def prep(raw_rows: list[Row]) -> list[Row]:
    """Normalize raw Mongo docs into computation rows; drop unusable ones."""
    out: list[Row] = []
    for r in raw_rows:
        if r.get("total_minor") is None:
            continue
        dt = eff_date(r)
        if dt is None:
            continue
        rr = dict(r)
        rr["_dt"] = dt
        rr["_day"] = dt.date().isoformat()
        rr["_ccy"] = (r.get("currency") or DEFAULT_CURRENCY).upper()
        out.append(rr)
    return out


def in_range(rows: list[Row], start: datetime, end: datetime) -> list[Row]:
    return [r for r in rows if start <= r["_dt"] < end]


def split_currency(rows: list[Row]) -> dict[str, list[Row]]:
    by: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by[r["_ccy"]].append(r)
    return dict(by)


def primary_currency(rows: list[Row]) -> str | None:
    by = split_currency(rows)
    if not by:
        return None
    return max(
        by.items(),
        key=lambda kv: (len(kv[1]), sum(x["total_minor"] for x in kv[1])),
    )[0]


def fmt_minor(minor: int, ccy: str) -> str:
    sign = "-" if minor < 0 else ""
    minor = abs(int(minor))
    return f"{sign}{ccy} {minor // 100:,}.{minor % 100:02d}"


# ------------------------------ aggregates --------------------------------

def totals(rows: list[Row]) -> dict[str, int]:
    return {"total_minor": sum(r["total_minor"] for r in rows), "count": len(rows)}


def avg_daily_minor(rows: list[Row], start: datetime, end: datetime, now: datetime) -> int:
    d = days_elapsed(start, end, now)
    return totals(rows)["total_minor"] // d


def top_by(rows: list[Row], field: str, n: int = 5) -> list[Row]:
    total = sum(r["total_minor"] for r in rows) or 1
    agg: dict[str, dict[str, int]] = defaultdict(lambda: {"total_minor": 0, "count": 0})
    for r in rows:
        key = (r.get(field) or _UNSET[field]).strip() or _UNSET[field]
        agg[key]["total_minor"] += r["total_minor"]
        agg[key]["count"] += 1
    items = [
        {field: k, **v, "share_pct": round(100 * v["total_minor"] / total, 1)}
        for k, v in agg.items()
    ]
    items.sort(key=lambda x: x["total_minor"], reverse=True)
    return items[:n]


def largest(rows: list[Row]) -> Row | None:
    if not rows:
        return None
    r = max(rows, key=lambda x: x["total_minor"])
    return {
        "id": str(r["_id"]) if r.get("_id") else None,
        "merchant": r.get("merchant"),
        "category": r.get("category"),
        "total_minor": r["total_minor"],
        "date": r["_day"],
    }


def by_day(rows: list[Row]) -> dict[str, int]:
    d: dict[str, int] = defaultdict(int)
    for r in rows:
        d[r["_day"]] += r["total_minor"]
    return dict(d)


def day_extremes(rows: list[Row]) -> tuple[Row | None, Row | None]:
    d = by_day(rows)
    if not d:
        return None, None
    hi = max(d.items(), key=lambda kv: kv[1])
    lo = min(d.items(), key=lambda kv: kv[1])
    return (
        {"date": hi[0], "total_minor": hi[1]},
        {"date": lo[0], "total_minor": lo[1]},
    )


def no_spend_days(rows: list[Row], start: datetime, end: datetime, now: datetime) -> int:
    cap = min(end, now)
    if cap <= start:
        return 0
    spent = {r["_day"] for r in rows}
    n, cur = 0, start
    while cur < cap:
        if cur.date().isoformat() not in spent:
            n += 1
        cur += ONE_DAY
    return n


# ------------------------------ time series -------------------------------

def _bucket_key(dt: datetime, granularity: str) -> str:
    if granularity == "day":
        return dt.date().isoformat()
    if granularity == "week":
        return (dt.date() - timedelta(days=dt.weekday())).isoformat()
    if granularity == "month":
        return dt.strftime("%Y-%m")
    return dt.strftime("%Y")


def _bucket_iter(start: datetime, end: datetime, granularity: str) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()
    cur = start
    while cur < end:
        k = _bucket_key(cur, granularity)
        if k not in seen:
            seen.add(k)
            keys.append(k)
        cur += ONE_DAY
    return keys


def series(rows: list[Row], granularity: str, start: datetime, end: datetime) -> list[Row]:
    agg: dict[str, dict[str, int]] = defaultdict(lambda: {"total_minor": 0, "count": 0})
    for r in in_range(rows, start, end):
        k = _bucket_key(r["_dt"], granularity)
        agg[k]["total_minor"] += r["total_minor"]
        agg[k]["count"] += 1
    return [
        {"bucket": k, "total_minor": agg[k]["total_minor"], "count": agg[k]["count"]}
        if k in agg
        else {"bucket": k, "total_minor": 0, "count": 0}
        for k in _bucket_iter(start, end, granularity)
    ]


# ---------------------------- insights engine -----------------------------

def _pct(cur: int, prev: int) -> float | None:
    return round(100 * (cur - prev) / prev, 1) if prev else None


def insights(
    cur: list[Row],
    prev: list[Row],
    month: str,
    ccy: str,
    start: datetime,
    end: datetime,
    now: datetime,
    recurring_items: list[Row] | None = None,
) -> list[Row]:
    """Deterministic, data-supported insights only — never fabricated."""
    out: list[Row] = []
    label = start.strftime("%B")
    ct, pt = totals(cur), totals(prev)

    if pt["count"] >= INSIGHT_MIN_PREV_RECEIPTS and pt["total_minor"] > 0:
        d = _pct(ct["total_minor"], pt["total_minor"])
        if d is not None and abs(d) >= 1:
            sev = "warning" if d >= 15 else ("positive" if d <= -5 else "info")
            out.append({
                "type": "total_mom",
                "severity": sev,
                "title": f"Spending {'up' if d > 0 else 'down'} {abs(d):.0f}% vs last month",
                "detail": (
                    f"{fmt_minor(ct['total_minor'], ccy)} in {label} vs "
                    f"{fmt_minor(pt['total_minor'], ccy)} previously."
                ),
                "delta_pct": d,
            })

    cats = top_by(cur, "category", 1)
    if cats and cats[0]["share_pct"] >= 20 and len(cur) >= 3:
        c = cats[0]
        out.append({
            "type": "largest_category",
            "severity": "info",
            "title": f"{c['category']} is your largest category ({c['share_pct']:.0f}%)",
            "detail": f"{fmt_minor(c['total_minor'], ccy)} across {c['count']} receipts.",
            "delta_pct": None,
        })

    if pt["count"] >= INSIGHT_MIN_PREV_RECEIPTS:
        cur_c = {i["category"]: i["total_minor"] for i in top_by(cur, "category", 1000)}
        prev_c = {i["category"]: i["total_minor"] for i in top_by(prev, "category", 1000)}
        moves = [
            (k, cur_c.get(k, 0) - prev_c.get(k, 0))
            for k in set(cur_c) | set(prev_c)
            if k != "(uncategorized)"
        ]
        if moves:
            up_k, up_v = max(moves, key=lambda m: m[1])
            dn_k, dn_v = min(moves, key=lambda m: m[1])
            if up_v > 0:
                out.append({
                    "type": "category_up",
                    "severity": "warning",
                    "title": f"{up_k} spending increased the most",
                    "detail": f"Up {fmt_minor(up_v, ccy)} vs last month.",
                    "delta_pct": _pct(cur_c.get(up_k, 0), prev_c.get(up_k, 0)),
                })
            if dn_v < 0:
                out.append({
                    "type": "category_down",
                    "severity": "positive",
                    "title": f"{dn_k} spending decreased this month",
                    "detail": f"Down {fmt_minor(-dn_v, ccy)} vs last month.",
                    "delta_pct": _pct(cur_c.get(dn_k, 0), prev_c.get(dn_k, 0)),
                })

    merch = top_by(cur, "merchant", 1)
    if merch and merch[0]["merchant"] != "(unknown)":
        m0 = merch[0]
        out.append({
            "type": "top_merchant",
            "severity": "info",
            "title": f"Most spent at {m0['merchant']} this month",
            "detail": f"{fmt_minor(m0['total_minor'], ccy)} across {m0['count']} visits.",
            "delta_pct": None,
        })

    hi, lo = day_extremes(cur)
    if hi and lo and hi["date"] != lo["date"]:
        out.append({
            "type": "day_extremes",
            "severity": "info",
            "title": f"Highest spending day: {hi['date']}",
            "detail": (
                f"{fmt_minor(hi['total_minor'], ccy)} that day; quietest spend day "
                f"was {lo['date']} ({fmt_minor(lo['total_minor'], ccy)})."
            ),
            "delta_pct": None,
        })

    prev_merchants = {(r.get("merchant") or "").strip().lower() for r in prev}
    new_rows = [
        r for r in cur
        if r.get("merchant") and r["merchant"].strip().lower() not in prev_merchants
    ]
    if prev and new_rows:
        nm = top_by(new_rows, "merchant", 1)[0]
        out.append({
            "type": "new_merchant",
            "severity": "info",
            "title": f"New this month: {nm['merchant']}",
            "detail": f"{fmt_minor(nm['total_minor'], ccy)} at a merchant not seen last month.",
            "delta_pct": None,
        })

    if recurring_items:
        rec_total = sum(
            i["avg_amount_minor"]
            for i in recurring_items
            if i["currency"] == ccy and i["cadence"] == "monthly"
        )
        if rec_total:
            out.append({
                "type": "recurring_total",
                "severity": "info",
                "title": f"Recurring merchants \u2248 {fmt_minor(rec_total, ccy)}/month",
                "detail": f"{len(recurring_items)} recurring merchants detected.",
                "delta_pct": None,
            })

    if pt["count"] >= INSIGHT_MIN_PREV_RECEIPTS and ct["count"]:
        ca = ct["total_minor"] // ct["count"]
        pa = pt["total_minor"] // max(1, pt["count"])
        d = _pct(ca, pa)
        if d is not None and abs(d) >= 10:
            out.append({
                "type": "avg_receipt",
                "severity": "info",
                "title": f"Average receipt {'up' if d > 0 else 'down'} {abs(d):.0f}%",
                "detail": f"{fmt_minor(ca, ccy)} now vs {fmt_minor(pa, ccy)} last month.",
                "delta_pct": d,
            })

    nsd = no_spend_days(cur, start, end, now)
    if nsd:
        out.append({
            "type": "no_spend_days",
            "severity": "positive",
            "title": f"{nsd} no-spend day{'s' if nsd != 1 else ''} in {label}",
            "detail": "Days with no recorded receipts.",
            "delta_pct": None,
        })
    return out


# --------------------------- recurring detection --------------------------

def _norm_merchant(m: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", m.lower())).strip()


def recurring(rows: list[Row], now: datetime) -> list[Row]:
    cutoff = now - timedelta(days=RECURRING_WINDOW_DAYS)
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for r in rows:
        m = (r.get("merchant") or "").strip()
        if not m or r["_dt"] < cutoff:
            continue
        groups[(_norm_merchant(m), r["_ccy"])].append(r)

    items: list[Row] = []
    for (_, ccy), rs in groups.items():
        if len(rs) < RECURRING_MIN_OCCURRENCES:
            continue
        rs.sort(key=lambda x: x["_dt"])
        gaps = [
            (b["_dt"] - a["_dt"]).total_seconds() / 86400
            for a, b in zip(rs, rs[1:], strict=False)
        ]
        gaps = [g for g in gaps if g > 0.5]
        if len(gaps) < 2:
            continue
        med = median(gaps)
        amounts = [r["total_minor"] for r in rs]
        m_amt = mean(amounts)
        cv = (pstdev(amounts) / m_amt) if m_amt else 1.0
        if cv > 0.6:
            continue
        if 5.5 <= med <= 8.5:
            cadence = "weekly"
        elif 24 <= med <= 38:
            cadence = "monthly"
        elif cv < 0.25:
            cadence = "irregular"
        else:
            continue
        spread_ok = (max(gaps) - min(gaps)) <= 0.35 * med
        confidence = round(
            min(1.0, 0.4 + (0.3 if cv < 0.25 else 0.1) + (0.3 if spread_ok else 0.1)), 2
        )
        display = Counter(r["merchant"].strip() for r in rs).most_common(1)[0][0]
        last = rs[-1]["_dt"]
        items.append({
            "merchant": display,
            "cadence": cadence,
            "occurrences": len(rs),
            "avg_amount_minor": int(m_amt),
            "currency": ccy,
            "last_seen": last.date().isoformat(),
            "next_expected": (last + timedelta(days=med)).date().isoformat(),
            "confidence": confidence,
        })
    items.sort(key=lambda i: i["avg_amount_minor"], reverse=True)
    return items


# ------------------------------ Mongo fetch -------------------------------

def _receipts_col(db: Any) -> Any:
    col = db["receipts"]
    return col if hasattr(col, "find") else col["receipts"]


def _base_query(user_id: str) -> Row:
    # Tolerates both soft-delete conventions; excludes total-less receipts.
    return {
        "user_id": user_id,
        "deleted": {"$ne": True},
        "deleted_at": None,
        "total_minor": {"$ne": None},
    }


async def fetch_rows(
    db: Any, user_id: str, start: datetime | None = None, end: datetime | None = None
) -> list[Row]:
    q = dict(_base_query(user_id))
    if start or end:
        rng: Row = {}
        if start:
            rng["$gte"] = start
        if end:
            rng["$lt"] = end
        q["$or"] = [{"purchased_at": rng}, {"purchased_at": None, "created_at": rng}]
    cur = _receipts_col(db).find(q, dict(_PROJ, _id=1))
    return prep([r async for r in cur])


async def fetch_recent(db: Any, user_id: str, limit: int = 5) -> list[Row]:
    q = {"user_id": user_id, "deleted": {"$ne": True}, "deleted_at": None}
    proj = dict(_PROJ, _id=1)
    cur = _receipts_col(db).find(q, proj).sort("created_at", -1).limit(limit)
    out: list[Row] = []
    async for r in cur:
        dt = eff_date(r)
        out.append({
            "id": str(r["_id"]),
            "merchant": r.get("merchant"),
            "category": r.get("category"),
            "total_minor": r.get("total_minor"),
            "currency": (r.get("currency") or DEFAULT_CURRENCY).upper(),
            "status": r.get("status"),
            "date": dt.date().isoformat() if dt else None,
        })
    return out


# --------------------------- endpoint composites --------------------------

def _empty_ccy(ccy: str) -> Row:
    return {
        "currency": ccy,
        "month_total_minor": 0,
        "month_count": 0,
        "avg_daily_minor": 0,
        "ytd_total_minor": 0,
        "largest": None,
        "top_merchants": [],
        "top_categories": [],
    }


async def _budgets_progress(
    db: Any, user_id: str, month_rows: list[Row],
    start: datetime, end: datetime, now: datetime,
) -> list[Row]:
    from app.services import budgets as budgets_svc  # local import avoids a cycle

    docs = await budgets_svc.live_budgets(db, user_id)
    if not docs:
        return []
    return budgets_svc.progress_for(docs, month_rows, start, end, now)


async def dashboard(db: Any, user_id: str, month: str, now: datetime) -> Row:
    start, end = month_bounds(month)
    p_start, _ = month_bounds(prev_month(month))
    year_start = datetime(start.year, 1, 1, tzinfo=UTC)
    fetch_start = min(p_start, year_start, now - timedelta(days=RECURRING_WINDOW_DAYS))
    fetch_end = max(end, floor_day(now) + ONE_DAY)
    rows = await fetch_rows(db, user_id, fetch_start, fetch_end)

    cur = in_range(rows, start, end)
    prev = in_range(rows, p_start, start)
    ytd = [r for r in rows if r["_dt"].year == start.year and r["_dt"] < end]
    pc = primary_currency(cur) or primary_currency(rows) or DEFAULT_CURRENCY

    currencies = []
    for ccy, crows in sorted(split_currency(cur).items(), key=lambda kv: kv[0] != pc):
        t = totals(crows)
        currencies.append({
            "currency": ccy,
            "month_total_minor": t["total_minor"],
            "month_count": t["count"],
            "avg_daily_minor": avg_daily_minor(crows, start, end, now),
            "ytd_total_minor": totals([r for r in ytd if r["_ccy"] == ccy])["total_minor"],
            "largest": largest(crows),
            "top_merchants": top_by(crows, "merchant"),
            "top_categories": top_by(crows, "category"),
        })
    if not currencies:
        currencies.append(_empty_ccy(pc))

    spark_start = floor_day(now) - timedelta(days=13)
    spark_end = floor_day(now) + ONE_DAY
    spark_rows = [r for r in in_range(rows, spark_start, spark_end) if r["_ccy"] == pc]
    rec_items = recurring(rows, now)
    ins = insights(
        [r for r in cur if r["_ccy"] == pc],
        [r for r in prev if r["_ccy"] == pc],
        month, pc, start, end, now, rec_items,
    )
    return {
        "month": month,
        "primary_currency": pc,
        "currencies": currencies,
        "sparkline_14d": series(spark_rows, "day", spark_start, spark_end),
        "insights": ins[:3],
        "recent": await fetch_recent(db, user_id),
        "budgets": await _budgets_progress(db, user_id, cur, start, end, now),
    }


async def trends(
    db: Any,
    user_id: str,
    granularity: str,
    start: datetime,
    end: datetime,
    currency: str | None,
) -> Row:
    rows = await fetch_rows(db, user_id, start, end)
    avail = sorted(split_currency(rows))
    ccy = (currency or primary_currency(rows) or DEFAULT_CURRENCY).upper()
    sel = [r for r in rows if r["_ccy"] == ccy]
    return {
        "granularity": granularity,
        "currency": ccy,
        "currencies_available": avail,
        "from": start.date().isoformat(),
        "to": (end - ONE_DAY).date().isoformat(),
        "series": series(sel, granularity, start, end),
    }


async def insights_for_month(db: Any, user_id: str, month: str, now: datetime) -> Row:
    start, end = month_bounds(month)
    p_start, _ = month_bounds(prev_month(month))
    fetch_start = min(p_start, now - timedelta(days=RECURRING_WINDOW_DAYS))
    rows = await fetch_rows(db, user_id, fetch_start, max(end, floor_day(now) + ONE_DAY))
    cur = in_range(rows, start, end)
    prev = in_range(rows, p_start, start)
    pc = primary_currency(cur) or primary_currency(rows) or DEFAULT_CURRENCY
    rec_items = recurring(rows, now)
    return {
        "month": month,
        "currency": pc,
        "insights": insights(
            [r for r in cur if r["_ccy"] == pc],
            [r for r in prev if r["_ccy"] == pc],
            month, pc, start, end, now, rec_items,
        ),
    }


async def recurring_for_user(db: Any, user_id: str, now: datetime) -> Row:
    rows = await fetch_rows(db, user_id, now - timedelta(days=RECURRING_WINDOW_DAYS), None)
    return {"items": recurring(rows, now)}


async def report(db: Any, user_id: str, month: str, now: datetime) -> Row:
    start, end = month_bounds(month)
    p_start, _ = month_bounds(prev_month(month))
    rows = await fetch_rows(db, user_id, p_start, end)
    cur = in_range(rows, start, end)
    prev = in_range(rows, p_start, start)
    pc = primary_currency(cur) or DEFAULT_CURRENCY
    cs = [r for r in cur if r["_ccy"] == pc]
    ps = [r for r in prev if r["_ccy"] == pc]
    ct, pt = totals(cs), totals(ps)
    others = [
        {"currency": ccy, **totals(crows)}
        for ccy, crows in sorted(split_currency(cur).items())
        if ccy != pc
    ]
    return {
        "month": month,
        "currency": pc,
        "totals": {
            "current": ct,
            "previous": pt,
            "delta_pct": _pct(ct["total_minor"], pt["total_minor"]),
        },
        "avg_daily_minor": avg_daily_minor(cs, start, end, now),
        "largest": largest(cs),
        "categories": top_by(cs, "category", 50),
        "merchants": top_by(cs, "merchant", 50),
        "daily": series(cs, "day", start, end),
        "insights": insights(cs, ps, month, pc, start, end, now),
        "other_currencies": others,
        "budgets": await _budgets_progress(db, user_id, cur, start, end, now),
    }
