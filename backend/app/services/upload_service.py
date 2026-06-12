"""Upload service — policy around direct-to-storage receipt uploads.

Holds the rules the storage adapter (a dumb DAO) must not: which content types
are allowed, the size ceiling, and the per-user object-key scheme. Issuing an
upload ticket validates the *claimed* type/size; ``verify_object`` re-checks the
*actual* object via HEAD after the client uploads, so a client cannot lie its
way past the size ceiling.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.config import Settings
from app.core.errors import ValidationError
from app.storage.base import ObjectInfo, ObjectStorage

# content-type -> canonical extension. This set is the allow-list.
ALLOWED_CONTENT_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}


@dataclass(frozen=True)
class UploadTicket:
    upload_url: str
    key: str
    content_type: str
    max_bytes: int
    expires_in: int


def validate_upload_request(content_type: str, size: int, max_bytes: int) -> None:
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise ValidationError(
            "Unsupported file type.",
            details={"allowed": sorted(ALLOWED_CONTENT_TYPES)},
        )
    if size <= 0:
        raise ValidationError("File size must be greater than zero.")
    if size > max_bytes:
        raise ValidationError(
            "File exceeds the maximum allowed size.",
            details={"max_bytes": max_bytes},
        )


def validate_object_info(info: ObjectInfo, max_bytes: int) -> None:
    if info.content_type not in ALLOWED_CONTENT_TYPES:
        raise ValidationError("Uploaded object has an unsupported content type.")
    if info.size <= 0 or info.size > max_bytes:
        raise ValidationError(
            "Uploaded object exceeds the maximum allowed size.",
            details={"max_bytes": max_bytes},
        )


def build_object_key(user_id: str, content_type: str) -> str:
    ext = ALLOWED_CONTENT_TYPES[content_type]
    now = datetime.now(UTC)
    return f"receipts/{user_id}/{now:%Y/%m}/{uuid.uuid4().hex}{ext}"


class UploadService:
    def __init__(self, storage: ObjectStorage, settings: Settings) -> None:
        self._storage = storage
        self._settings = settings

    async def create_upload_ticket(
        self, user_id: str, content_type: str, size: int
    ) -> UploadTicket:
        validate_upload_request(
            content_type, size, self._settings.s3_max_upload_bytes
        )
        key = build_object_key(user_id, content_type)
        url = await self._storage.presign_upload(
            key, content_type, self._settings.s3_presign_expiry_seconds
        )
        return UploadTicket(
            upload_url=url,
            key=key,
            content_type=content_type,
            max_bytes=self._settings.s3_max_upload_bytes,
            expires_in=self._settings.s3_presign_expiry_seconds,
        )

    async def verify_object(self, key: str) -> ObjectInfo:
        info = await self._storage.stat_object(key)  # NotFoundError if missing
        validate_object_info(info, self._settings.s3_max_upload_bytes)
        return info

    async def download_url(self, key: str) -> str:
        return await self._storage.presign_download(
            key, self._settings.s3_presign_expiry_seconds
        )

    async def delete(self, key: str) -> None:
        await self._storage.delete(key)

    async def get_bytes(self, key: str) -> bytes:
        return await self._storage.get_bytes(key)
