"""Billing endpoints.

/google/verify and /apple/verify are authenticated — proof binds to the
calling account. /apple/notifications is UNauthenticated by design: Apple's
servers post it; authenticity comes from the JWS signature chain, not a
bearer token.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, Field

from app.api.v1.deps import get_current_user
from app.core.container import get_billing_service
from app.models.user import User
from app.services.billing_service import BillingService

router = APIRouter(prefix="/billing", tags=["billing"])


class GoogleVerifyRequest(BaseModel):
    model_config = {"extra": "forbid"}

    purchase_token: str = Field(min_length=1, max_length=4096)
    product_id: str = Field(min_length=1, max_length=256)


class AppleVerifyRequest(BaseModel):
    model_config = {"extra": "forbid"}

    signed_transaction: str = Field(min_length=1)


@router.post("/google/verify")
async def verify_google(
    body: GoogleVerifyRequest,
    current: User = Depends(get_current_user),
    service: BillingService = Depends(get_billing_service),
) -> dict:
    return await service.verify_google(current, body.purchase_token, body.product_id)


@router.post("/apple/verify")
async def verify_apple(
    body: AppleVerifyRequest,
    current: User = Depends(get_current_user),
    service: BillingService = Depends(get_billing_service),
) -> dict:
    return await service.verify_apple(current, body.signed_transaction)


@router.post("/apple/notifications", status_code=200)
async def apple_notifications(
    payload: dict = Body(...),
    service: BillingService = Depends(get_billing_service),
) -> dict:
    signed = payload.get("signedPayload")
    if signed:
        await service.handle_apple_notification(signed)
    # Always 200 — Apple retries non-2xx, and a malformed body has nothing
    # for us anyway (signature verification inside guards authenticity).
    return {"status": "ok"}
