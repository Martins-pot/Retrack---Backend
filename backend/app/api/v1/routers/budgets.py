"""Budgets endpoints (Day 14). Same conventions as analytics_plus: dict
responses, auth via get_current_user, db via get_db."""
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from app.api.v1.deps import get_current_user
from app.core.db import get_db
from app.models.user import User
from app.services import budgets as budgets_svc

router = APIRouter(prefix="/budgets", tags=["budgets"])

_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


class BudgetCreate(BaseModel):
    scope: Literal["overall", "category"]
    category: str | None = Field(default=None, max_length=64)
    currency: str = Field(pattern="^[A-Za-z]{3}$")
    amount_minor: int = Field(gt=0)

    @model_validator(mode="after")
    def _category_matches_scope(self):
        if self.scope == "category" and not (self.category or "").strip():
            raise ValueError("category is required when scope is 'category'")
        if self.scope == "overall":
            self.category = None
        return self


class BudgetPatch(BaseModel):
    amount_minor: int | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, min_length=1, max_length=64)


def _now() -> datetime:
    return datetime.now(UTC)


@router.get("")
async def list_budgets(
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    return await budgets_svc.list_public(db, current.id)


@router.post("", status_code=201)
async def create_budget(
    body: BudgetCreate,
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    created = await budgets_svc.create(
        db, current.id, body.scope, body.category, body.currency, body.amount_minor, _now()
    )
    if created is None:
        raise HTTPException(status_code=409, detail="A budget for this slot already exists.")
    return created


@router.get("/progress")
async def budget_progress(
    current: User = Depends(get_current_user),
    month: str | None = Query(default=None, pattern=_MONTH),
    db=Depends(get_db),
):
    return await budgets_svc.progress(
        db, current.id, month or _now().strftime("%Y-%m"), _now()
    )


@router.patch("/{budget_id}")
async def patch_budget(
    budget_id: str,
    body: BudgetPatch,
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    if body.amount_minor is None and body.category is None:
        raise HTTPException(status_code=422, detail="Provide amount_minor and/or category.")
    res = await budgets_svc.patch(
        db, current.id, budget_id, body.amount_minor, body.category, _now()
    )
    if res == "not_found":
        raise HTTPException(status_code=404, detail="Budget not found.")
    if res == "invalid_category":
        raise HTTPException(
            status_code=422, detail="category applies only to category-scoped budgets."
        )
    if res == "conflict":
        raise HTTPException(status_code=409, detail="A budget for this slot already exists.")
    return res


@router.delete("/{budget_id}", status_code=204)
async def delete_budget(
    budget_id: str,
    current: User = Depends(get_current_user),
    db=Depends(get_db),
):
    if not await budgets_svc.delete(db, current.id, budget_id, _now()):
        raise HTTPException(status_code=404, detail="Budget not found.")
