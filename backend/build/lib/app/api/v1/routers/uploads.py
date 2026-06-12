"""Upload endpoints — issue presigned tickets for direct-to-storage uploads."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.v1.deps import get_current_user
from app.core.container import get_upload_service
from app.models.user import User
from app.schemas.uploads import PresignUploadRequest, PresignUploadResponse
from app.services.upload_service import UploadService

router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post("/presign", response_model=PresignUploadResponse)
async def presign_upload(
    body: PresignUploadRequest,
    current: User = Depends(get_current_user),
    service: UploadService = Depends(get_upload_service),
) -> PresignUploadResponse:
    ticket = await service.create_upload_ticket(
        current.id, body.content_type, body.size
    )
    return PresignUploadResponse(
        upload_url=ticket.upload_url,
        key=ticket.key,
        method="PUT",
        headers={"Content-Type": ticket.content_type},
        max_bytes=ticket.max_bytes,
        expires_in=ticket.expires_in,
    )
