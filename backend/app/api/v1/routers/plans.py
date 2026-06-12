"""Plan/entitlement introspection — GET /plans/me.

Plain-dict response by design (Phase A convention): the KMP client's DTOs are
tolerant, and there is no ``_public()`` kwargs surface to forget.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.v1.deps import get_current_user
from app.core.container import (
    get_billing_service,
    get_entitlements_service,
    get_user_repo,
)
from app.core.logging import get_logger
from app.models.user import User
from app.services.billing_service import BillingService
from app.services.entitlements import EntitlementsService

log = get_logger("app.plans")

router = APIRouter(prefix="/plans", tags=["plans"])


@router.get("/me")
async def my_plan(
    current: User = Depends(get_current_user),
    service: EntitlementsService = Depends(get_entitlements_service),
    billing: BillingService = Depends(get_billing_service),
) -> dict:
    # Lazy reconciliation: a Google-sourced premium near expiry gets
    # re-verified here, exactly when entitlement truth is consulted. Best
    # effort — a Google hiccup must never break the plan readout.
    try:
        await billing.reconcile_if_stale(current)
        refreshed = await get_user_repo().get_by_id(current.id)
        if refreshed is not None:
            current = refreshed
    except Exception:  # noqa: BLE001 - deliberate best-effort boundary
        log.warning("plans_reconcile_failed", extra={"user_id": current.id})
    return await service.me_payload(current)
