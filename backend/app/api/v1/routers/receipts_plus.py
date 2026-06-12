"""Receipts+ endpoints (Day 15): search, export, duplicates.

MUST be included BEFORE the main receipts router so /receipts/search,
/receipts/export, and /receipts/duplicates are not captured by the
/receipts/{receipt_id} path parameter.
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response

from app.api.v1.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.services import receipts_plus as rp

router = APIRouter(prefix="/receipts", tags=["receipts"])

_DATE = r"^\d{4}-\d{2}-\d{2}$"


def _parse(date_from: str | None, date_to: str | None):
    start = end = None
    if date_from:
        start = datetime.fromisoformat(date_from).replace(tzinfo=UTC)
    if date_to:
        end = datetime.fromisoformat(date_to).replace(tzinfo=UTC) + rp.ap.ONE_DAY
    return start, end


@router.get("/search")
async def search_receipts(
    current: User = Depends(get_current_user),
    q: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, max_length=32),
    category: str | None = Query(default=None, max_length=64),
    tag: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None, alias="from", pattern=_DATE),
    date_to: str | None = Query(default=None, alias="to", pattern=_DATE),
    min_total: int | None = Query(default=None, ge=0),
    max_total: int | None = Query(default=None, ge=0),
    sort: str = Query(default="date", pattern="^(date|amount|merchant)$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db=Depends(get_db),
):
    start, end = _parse(date_from, date_to)
    return await rp.search(
        db, current.id,
        q=q, status=status, category=category, tag=tag,
        start=start, end=end, min_total=min_total, max_total=max_total,
        sort=sort, order=order, limit=limit, offset=offset,
    )


@router.get("/export")
async def export_receipts(
    current: User = Depends(get_current_user),
    fmt: str = Query(default="csv", alias="format", pattern="^(csv|json)$"),
    q: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, max_length=32),
    category: str | None = Query(default=None, max_length=64),
    tag: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None, alias="from", pattern=_DATE),
    date_to: str | None = Query(default=None, alias="to", pattern=_DATE),
    min_total: int | None = Query(default=None, ge=0),
    max_total: int | None = Query(default=None, ge=0),
    db=Depends(get_db),
):
    start, end = _parse(date_from, date_to)
    records = await rp.export_records(
        db, current.id,
        q=q, status=status, category=category, tag=tag,
        start=start, end=end, min_total=min_total, max_total=max_total,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    if fmt == "json":
        return {"items": records, "count": len(records)}
    return Response(
        content=rp.to_csv(records),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="receipts-{stamp}.csv"'},
    )


@router.get("/duplicates")
async def duplicate_receipts(
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    return await rp.duplicates(db, current.id)
