"""Spend-analytics endpoints — all user-scoped, grouped per currency."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.api.v1.deps import get_current_user
from app.core.container import get_analytics_repo
from app.models.user import User
from app.repositories.analytics_repo import AnalyticsRepository
from app.schemas.analytics import (
    CategoryResponse,
    CategoryTotal,
    CurrencyTotal,
    MonthResponse,
    MonthTotal,
    SummaryResponse,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary", response_model=SummaryResponse)
async def spend_summary(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    currency: str | None = Query(default=None, max_length=8),
    current: User = Depends(get_current_user),
    repo: AnalyticsRepository = Depends(get_analytics_repo),
) -> SummaryResponse:
    rows = await repo.summary(
        current.id, date_from=date_from, date_to=date_to, currency=currency
    )
    by_currency = [CurrencyTotal(**r) for r in rows]
    return SummaryResponse(
        count=sum(r.count for r in by_currency), by_currency=by_currency
    )


@router.get("/by-category", response_model=CategoryResponse)
async def spend_by_category(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    currency: str | None = Query(default=None, max_length=8),
    current: User = Depends(get_current_user),
    repo: AnalyticsRepository = Depends(get_analytics_repo),
) -> CategoryResponse:
    rows = await repo.by_category(
        current.id, date_from=date_from, date_to=date_to, currency=currency
    )
    return CategoryResponse(items=[CategoryTotal(**r) for r in rows])


@router.get("/by-month", response_model=MonthResponse)
async def spend_by_month(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    currency: str | None = Query(default=None, max_length=8),
    current: User = Depends(get_current_user),
    repo: AnalyticsRepository = Depends(get_analytics_repo),
) -> MonthResponse:
    rows = await repo.by_month(
        current.id, date_from=date_from, date_to=date_to, currency=currency
    )
    return MonthResponse(items=[MonthTotal(**r) for r in rows])
