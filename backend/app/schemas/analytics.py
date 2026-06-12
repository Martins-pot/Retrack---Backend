"""Response schemas for spend analytics."""

from __future__ import annotations

from pydantic import BaseModel


class CurrencyTotal(BaseModel):
    currency: str | None
    total_minor: int
    count: int


class SummaryResponse(BaseModel):
    count: int
    by_currency: list[CurrencyTotal]


class CategoryTotal(BaseModel):
    currency: str | None
    category: str | None
    total_minor: int
    count: int


class CategoryResponse(BaseModel):
    items: list[CategoryTotal]


class MonthTotal(BaseModel):
    month: str
    currency: str | None
    total_minor: int
    count: int


class MonthResponse(BaseModel):
    items: list[MonthTotal]
