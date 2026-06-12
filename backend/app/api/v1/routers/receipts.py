"""Receipt endpoints — user-scoped CRUD with idempotent creation."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.v1.deps import get_current_user
from app.core.container import get_entitlements_service, get_receipt_service
from app.models.receipt import Receipt, ReceiptStatus
from app.models.user import User
from app.schemas.receipts import (
    DownloadUrlResponse,
    ReceiptCreate,
    ReceiptListResponse,
    ReceiptPublic,
    ReceiptUpdate,
)
from app.services.auth_service import AuditContext
from app.services.entitlements import EntitlementsService
from app.services.receipt_service import ReceiptService

router = APIRouter(prefix="/receipts", tags=["receipts"])


def _public(receipt: Receipt) -> ReceiptPublic:
    return ReceiptPublic(
        tax_minor=receipt.tax_minor,
        line_items=receipt.line_items,
        reference=receipt.reference,
        merchant_address=receipt.merchant_address,
        id=receipt.id,
        object_key=receipt.object_key,
        content_type=receipt.content_type,
        file_size=receipt.file_size,
        status=receipt.status,
        merchant=receipt.merchant,
        total_minor=receipt.total_minor,
        currency=receipt.currency,
        purchased_at=receipt.purchased_at,
        category=receipt.category,
        note=receipt.note,
        tags=receipt.tags,
        ocr_confidence=receipt.ocr_confidence,
        extraction_confidence=receipt.extraction_confidence,
        ocr_error=receipt.ocr_error,
        user_overridden_fields=receipt.user_overridden_fields,
        version=receipt.version,
        created_at=receipt.created_at,
        updated_at=receipt.updated_at,
    )


def _ctx(request: Request) -> AuditContext:
    return AuditContext(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


@router.post("", response_model=ReceiptPublic, status_code=status.HTTP_201_CREATED)
async def create_receipt(
    request: Request,
    response: Response,
    body: ReceiptCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
    entitlements: EntitlementsService = Depends(get_entitlements_service),
) -> ReceiptPublic:
    # Free-plan monthly scan cap. In soak mode this is a no-op; once enforced,
    # a capped user gets a 403 with the used/limit message (Day 30 maps it to
    # the paywall client-side).
    await entitlements.check_receipt_quota(current)
    receipt, replayed = await service.create(
        current.id, body.model_dump(), idempotency_key, ctx=_ctx(request)
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return _public(receipt)


@router.get("", response_model=ReceiptListResponse)
async def list_receipts(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: ReceiptStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=200),
    category: str | None = Query(default=None, max_length=100),
    currency: str | None = Query(default=None, max_length=8),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    min_total: int | None = Query(default=None, ge=0),
    max_total: int | None = Query(default=None, ge=0),
    sort: str | None = Query(default=None),
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> ReceiptListResponse:
    page = await service.list(
        current.id,
        limit=limit,
        offset=offset,
        status=status_filter,
        q=q,
        category=category,
        currency=currency,
        date_from=date_from,
        date_to=date_to,
        min_total=min_total,
        max_total=max_total,
        sort=sort,
    )
    return ReceiptListResponse(
        items=[_public(r) for r in page.items],
        limit=limit,
        offset=offset,
        has_more=page.has_more,
    )


@router.get("/{receipt_id}", response_model=ReceiptPublic)
async def get_receipt(
    receipt_id: str,
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> ReceiptPublic:
    return _public(await service.get(current.id, receipt_id))


@router.patch("/{receipt_id}", response_model=ReceiptPublic)
async def update_receipt(
    request: Request,
    receipt_id: str,
    body: ReceiptUpdate,
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> ReceiptPublic:
    changes = body.model_dump(exclude_unset=True)
    updated = await service.update(current.id, receipt_id, changes, ctx=_ctx(request))
    return _public(updated)


@router.delete("/{receipt_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_receipt(
    request: Request,
    receipt_id: str,
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> Response:
    await service.delete(current.id, receipt_id, ctx=_ctx(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{receipt_id}/reprocess",
    response_model=ReceiptPublic,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_receipt(
    request: Request,
    receipt_id: str,
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> ReceiptPublic:
    receipt = await service.reprocess(current.id, receipt_id, ctx=_ctx(request))
    return _public(receipt)


@router.get("/{receipt_id}/download-url", response_model=DownloadUrlResponse)
async def receipt_download_url(
    receipt_id: str,
    current: User = Depends(get_current_user),
    service: ReceiptService = Depends(get_receipt_service),
) -> DownloadUrlResponse:
    url = await service.download_url(current.id, receipt_id)
    return DownloadUrlResponse(download_url=url)
