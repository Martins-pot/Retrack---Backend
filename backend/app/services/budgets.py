"""Budgets (Day 14): monthly budgets per (scope, category, currency) slot.

- scope "overall" budgets one currency's total; scope "category" budgets a
  single category within a currency. One LIVE budget per slot.
- Progress is a pure function over the same prepped receipt rows that
  analytics_plus produces, so it unit-tests offline and the dashboard can
  reuse rows it already fetched.
- Status: on_track | warning (>=80%) | exceeded (spent >= amount). The pace
  projection (linear extrapolation over elapsed days) only computes while
  the month is still running — closed months get None.
- "Notifications" are these computed flags rendered in-app; no push infra
  exists and adding it is out of the zero-new-cost scope.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.services import analytics_plus as ap

Row = dict[str, Any]

WARNING_PCT = 80.0


def _col(db: Any) -> Any:
    col = db["budgets"]
    return col if hasattr(col, "find") else col["budgets"]


def _norm_cat(category: str | None) -> str | None:
    c = (category or "").strip().casefold()
    return c or None


def slot_of(scope: str, category: str | None, currency: str) -> tuple[str, str | None, str]:
    return (scope, _norm_cat(category) if scope == "category" else None, currency.upper())


def find_conflict(
    existing: list[Row],
    scope: str,
    category: str | None,
    currency: str,
    ignore_id: str | None = None,
) -> Row | None:
    target = slot_of(scope, category, currency)
    for b in existing:
        if b["_id"] == ignore_id:
            continue
        if slot_of(b["scope"], b.get("category"), b["currency"]) == target:
            return b
    return None


def public(b: Row) -> Row:
    return {
        "id": b["_id"],
        "scope": b["scope"],
        "category": b.get("category"),
        "currency": b["currency"],
        "amount_minor": b["amount_minor"],
        "period": b.get("period", "monthly"),
        "created_at": ap.utc(b["created_at"]).isoformat() if b.get("created_at") else None,
        "updated_at": ap.utc(b["updated_at"]).isoformat() if b.get("updated_at") else None,
    }


def status_for(spent_minor: int, amount_minor: int) -> str:
    if spent_minor >= amount_minor:
        return "exceeded"
    if 100.0 * spent_minor / amount_minor >= WARNING_PCT:
        return "warning"
    return "on_track"


def progress_for(
    budgets: list[Row],
    month_rows: list[Row],
    start: datetime,
    end: datetime,
    now: datetime,
) -> list[Row]:
    """Per-budget progress from prepped receipt rows for the month."""
    month_days = max(1, (end - start).days)
    elapsed = ap.days_elapsed(start, end, now)
    running = now < end
    out: list[Row] = []
    for b in budgets:
        ccy = b["currency"].upper()
        cat = _norm_cat(b.get("category"))
        sel = [
            r for r in month_rows
            if r["_ccy"] == ccy
            and (
                b["scope"] == "overall"
                or (r.get("category") or "").strip().casefold() == cat
            )
        ]
        spent = sum(r["total_minor"] for r in sel)
        amount = b["amount_minor"]
        projected = int(spent * month_days / elapsed) if (running and elapsed) else None
        out.append({
            **public(b),
            "spent_minor": spent,
            "remaining_minor": max(0, amount - spent),
            "pct": round(100.0 * spent / amount, 1),
            "status": status_for(spent, amount),
            "projected_minor": projected,
            "pace_exceeds": bool(projected and projected > amount and spent < amount),
            "receipt_count": len(sel),
        })
    out.sort(key=lambda x: x["pct"], reverse=True)
    return out


# ------------------------------ Mongo layer -------------------------------

async def live_budgets(db: Any, user_id: str) -> list[Row]:
    q = {"user_id": user_id, "deleted": {"$ne": True}}
    return [b async for b in _col(db).find(q).sort("created_at", 1)]


async def list_public(db: Any, user_id: str) -> Row:
    return {"items": [public(b) for b in await live_budgets(db, user_id)]}


async def create(
    db: Any,
    user_id: str,
    scope: str,
    category: str | None,
    currency: str,
    amount_minor: int,
    now: datetime,
) -> Row | None:
    existing = await live_budgets(db, user_id)
    if find_conflict(existing, scope, category, currency):
        return None
    doc = {
        "_id": uuid.uuid4().hex,
        "user_id": user_id,
        "scope": scope,
        "category": category.strip() if (scope == "category" and category) else None,
        "currency": currency.upper(),
        "amount_minor": int(amount_minor),
        "period": "monthly",
        "created_at": now,
        "updated_at": now,
        "deleted": False,
    }
    await _col(db).insert_one(doc)
    return public(doc)


async def patch(
    db: Any,
    user_id: str,
    budget_id: str,
    amount_minor: int | None,
    category: str | None,
    now: datetime,
) -> Row | str:
    existing = await live_budgets(db, user_id)
    target = next((b for b in existing if b["_id"] == budget_id), None)
    if target is None:
        return "not_found"
    updates: Row = {"updated_at": now}
    if amount_minor is not None:
        updates["amount_minor"] = int(amount_minor)
    if category is not None:
        if target["scope"] != "category":
            return "invalid_category"
        if find_conflict(existing, "category", category, target["currency"], ignore_id=budget_id):
            return "conflict"
        updates["category"] = category.strip()
    await _col(db).update_one({"_id": budget_id, "user_id": user_id}, {"$set": updates})
    return public({**target, **updates})


async def delete(db: Any, user_id: str, budget_id: str, now: datetime) -> bool:
    res = await _col(db).update_one(
        {"_id": budget_id, "user_id": user_id, "deleted": {"$ne": True}},
        {"$set": {"deleted": True, "updated_at": now}},
    )
    return res.modified_count == 1


async def progress(db: Any, user_id: str, month: str, now: datetime) -> Row:
    start, end = ap.month_bounds(month)
    budgets = await live_budgets(db, user_id)
    rows = await ap.fetch_rows(db, user_id, start, end) if budgets else []
    return {"month": month, "items": progress_for(budgets, rows, start, end, now)}
