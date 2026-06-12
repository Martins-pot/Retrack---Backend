"""Analytics+ endpoints (Day 13): dashboard, trends, insights, recurring, report.

Generated against routers/analytics.py conventions (same auth dependency,
same mount). Dict responses by design — the client DTOs are tolerant, and
there is no explicit-kwargs schema landmine here.
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query

from app.api.v1.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.services import analytics_plus as ap

router = APIRouter(prefix="/analytics", tags=["analytics"])

_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
_DATE = r"^\d{4}-\d{2}-\d{2}$"


def _user_id(u) -> str:
    if isinstance(u, str):
        return u
    if isinstance(u, dict):
        return str(u.get("_id") or u.get("id"))
    return str(getattr(u, "id", None) or u._id)


def _now() -> datetime:
    return datetime.now(UTC)


def _month_or_now(month: str | None) -> str:
    return month or _now().strftime("%Y-%m")


@router.get("/dashboard")
async def dashboard(
    current: User = Depends(get_current_user),
    month: str | None = Query(default=None, pattern=_MONTH),
    db=Depends(get_db),
):
    return await ap.dashboard(db, _user_id(current.id), _month_or_now(month), _now())


@router.get("/trends")
async def trends(
    current: User = Depends(get_current_user),
    granularity: str = Query(default="month", pattern="^(day|week|month|year)$"),
    start: str | None = Query(default=None, alias="from", pattern=_DATE),
    end: str | None = Query(default=None, alias="to", pattern=_DATE),
    currency: str | None = Query(default=None, pattern="^[A-Za-z]{3}$"),
    db=Depends(get_db),
):
    r_start, r_end = ap.default_range(granularity, _now())
    if start:
        r_start = datetime.fromisoformat(start).replace(tzinfo=UTC)
    if end:
        r_end = datetime.fromisoformat(end).replace(tzinfo=UTC) + ap.ONE_DAY
    return await ap.trends(db, _user_id(current.id), granularity, r_start, r_end, currency)


@router.get("/insights")
async def insights(
    current: User = Depends(get_current_user),
    month: str | None = Query(default=None, pattern=_MONTH),
    db=Depends(get_db),
):
    return await ap.insights_for_month(db, _user_id(current.id), _month_or_now(month), _now())


@router.get("/recurring")
async def recurring(
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    return await ap.recurring_for_user(db, _user_id(current.id), _now())


@router.get("/report")
async def report(
    current: User = Depends(get_current_user),
    month: str | None = Query(default=None, pattern=_MONTH),
    db=Depends(get_db),
):
    return await ap.report(db, _user_id(current.id), _month_or_now(month), _now())
