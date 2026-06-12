"""Receipts+ (Day 15): advanced search, CSV/JSON export, duplicate detection.

Same design rules as analytics_plus: pure functions for everything
decidable offline, a thin Mongo layer on top, money in integer minor
units, soft-delete tolerated in both conventions.

Duplicates are computed ON READ — same calendar day, same total_minor,
same currency, normalized-equal merchant — rather than stored at create
time. Zero schema change, and the heuristic can evolve without a
migration.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.services import analytics_plus as ap

Row = dict[str, Any]

EXPORT_CAP = 5000

_LIST_PROJ = {
    "merchant": 1,
    "category": 1,
    "total_minor": 1,
    "currency": 1,
    "purchased_at": 1,
    "created_at": 1,
    "status": 1,
    "tags": 1,
}

_EXPORT_PROJ = dict(
    _LIST_PROJ,
    note=1,
    tax_minor=1,
    reference=1,
    merchant_address=1,
)

CSV_COLUMNS = [
    "id", "date", "merchant", "category", "amount", "currency",
    "amount_minor", "tax_minor", "status", "tags", "note",
    "reference", "merchant_address",
]


# ------------------------------ pure layer --------------------------------

def build_query(
    user_id: str,
    q: str | None = None,
    status: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    min_total: int | None = None,
    max_total: int | None = None,
) -> Row:
    query: Row = {"user_id": user_id, "deleted": {"$ne": True}, "deleted_at": None}
    if q:
        query["merchant"] = {"$regex": re.escape(q.strip()), "$options": "i"}
    if status:
        query["status"] = status
    if category:
        query["category"] = {"$regex": f"^{re.escape(category.strip())}$", "$options": "i"}
    if tag:
        query["tags"] = tag
    rng: Row = {}
    if min_total is not None:
        rng["$gte"] = int(min_total)
    if max_total is not None:
        rng["$lte"] = int(max_total)
    if rng:
        query["total_minor"] = rng
    drng: Row = {}
    if start:
        drng["$gte"] = start
    if end:
        drng["$lt"] = end
    if drng:
        query["$or"] = [{"purchased_at": drng}, {"purchased_at": None, "created_at": drng}]
    return query


def sort_spec(sort: str, order: str) -> list[tuple[str, int]]:
    d = 1 if order == "asc" else -1
    if sort == "amount":
        return [("total_minor", d), ("created_at", -1)]
    if sort == "merchant":
        return [("merchant", d), ("created_at", -1)]
    return [("purchased_at", d), ("created_at", d)]


def human_amount(minor: int | None) -> str:
    if minor is None:
        return ""
    sign = "-" if minor < 0 else ""
    m = abs(int(minor))
    return f"{sign}{m // 100}.{m % 100:02d}"


def list_item(doc: Row) -> Row:
    dt = ap.eff_date(doc)
    return {
        "id": str(doc["_id"]),
        "merchant": doc.get("merchant"),
        "category": doc.get("category"),
        "total_minor": doc.get("total_minor"),
        "currency": (doc.get("currency") or ap.DEFAULT_CURRENCY).upper(),
        "status": doc.get("status"),
        "tags": doc.get("tags") or [],
        "date": dt.date().isoformat() if dt else None,
    }


def export_record(doc: Row) -> Row:
    dt = ap.eff_date(doc)
    return {
        "id": str(doc["_id"]),
        "date": dt.date().isoformat() if dt else "",
        "merchant": doc.get("merchant") or "",
        "category": doc.get("category") or "",
        "amount": human_amount(doc.get("total_minor")),
        "currency": (doc.get("currency") or ap.DEFAULT_CURRENCY).upper(),
        "amount_minor": doc.get("total_minor"),
        "tax_minor": doc.get("tax_minor"),
        "status": doc.get("status") or "",
        "tags": ";".join(doc.get("tags") or []),
        "note": doc.get("note") or "",
        "reference": doc.get("reference") or "",
        "merchant_address": doc.get("merchant_address") or "",
    }


def to_csv(records: list[Row]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for rec in records:
        writer.writerow({k: ("" if rec.get(k) is None else rec.get(k)) for k in CSV_COLUMNS})
    return buf.getvalue()


def duplicate_groups(rows: list[Row]) -> list[Row]:
    """Group prepped rows by (day, amount, currency, normalized merchant);
    only groups with 2+ receipts are suspects."""
    groups: dict[tuple[str, int, str, str], list[Row]] = defaultdict(list)
    for r in rows:
        key = (
            r["_day"],
            r["total_minor"],
            r["_ccy"],
            ap._norm_merchant(r.get("merchant") or ""),
        )
        groups[key].append(r)
    out: list[Row] = []
    for (day, total, ccy, _), rs in groups.items():
        if len(rs) < 2:
            continue
        out.append({
            "date": day,
            "total_minor": total,
            "currency": ccy,
            "merchant": next((r["merchant"] for r in rs if r.get("merchant")), None),
            "receipts": [
                {"id": str(r["_id"]), "merchant": r.get("merchant"), "status": r.get("status")}
                for r in sorted(rs, key=lambda x: str(x["_id"]))
            ],
        })
    out.sort(key=lambda g: g["date"], reverse=True)
    return out


# ------------------------------ Mongo layer -------------------------------

async def search(
    db: Any,
    user_id: str,
    *,
    q: str | None,
    status: str | None,
    category: str | None,
    tag: str | None,
    start: datetime | None,
    end: datetime | None,
    min_total: int | None,
    max_total: int | None,
    sort: str,
    order: str,
    limit: int,
    offset: int,
) -> Row:
    query = build_query(user_id, q, status, category, tag, start, end, min_total, max_total)
    col = ap._receipts_col(db)
    total = await col.count_documents(query)
    cur = col.find(query, _LIST_PROJ).sort(sort_spec(sort, order)).skip(offset).limit(limit)
    items = [list_item(doc) async for doc in cur]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def export_records(
    db: Any,
    user_id: str,
    *,
    q: str | None,
    status: str | None,
    category: str | None,
    tag: str | None,
    start: datetime | None,
    end: datetime | None,
    min_total: int | None,
    max_total: int | None,
) -> list[Row]:
    query = build_query(user_id, q, status, category, tag, start, end, min_total, max_total)
    cur = (
        ap._receipts_col(db)
        .find(query, _EXPORT_PROJ)
        .sort([("purchased_at", -1), ("created_at", -1)])
        .limit(EXPORT_CAP)
    )
    return [export_record(doc) async for doc in cur]


async def duplicates(db: Any, user_id: str) -> Row:
    rows = await ap.fetch_rows(db, user_id)
    groups = duplicate_groups(rows)
    return {"groups": groups, "group_count": len(groups)}
