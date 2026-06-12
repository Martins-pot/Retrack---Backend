"""Account endpoints — profile, data export, and account deletion."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.v1.deps import get_current_user
from app.core.container import get_account_service
from app.models.user import User
from app.schemas.account import (
    AccountDeletionResponse,
    AccountExportResponse,
    UserProfile,
)
from app.services.account_service import AccountService

router = APIRouter(prefix="/account", tags=["account"])


@router.get("", response_model=UserProfile)
async def get_profile(current: User = Depends(get_current_user)) -> UserProfile:
    return UserProfile.model_validate(current, from_attributes=True)


@router.get("/export", response_model=AccountExportResponse)
async def export_account(
    current: User = Depends(get_current_user),
    service: AccountService = Depends(get_account_service),
) -> AccountExportResponse:
    return await service.export(current.id)


@router.delete("", response_model=AccountDeletionResponse)
async def delete_account(
    current: User = Depends(get_current_user),
    service: AccountService = Depends(get_account_service),
) -> AccountDeletionResponse:
    deleted = await service.delete(current.id)
    return AccountDeletionResponse(deleted=deleted)
