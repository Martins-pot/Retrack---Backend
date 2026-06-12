"""S3-protocol storage client.

One client speaks to MinIO (local), Cloudflare R2, or AWS S3 — only the endpoint
and credentials change. Path-style addressing is forced so presigned URLs work
against MinIO/R2 (which do not support virtual-host buckets). boto3 is
synchronous, so network calls run in a threadpool; URL signing is local and
returns directly.
"""

from __future__ import annotations

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.storage.base import ObjectInfo, ObjectStorage

log = get_logger("app.storage")

_MISSING_CODES = {"404", "NoSuchKey", "NotFound"}


class S3Storage(ObjectStorage):
    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=5,
                retries={"max_attempts": 1},
            ),
        )

        # Presign-only client. generate_presigned_url is pure local signing, so
        # this client never opens a connection — it exists only so the signed
        # host/path match what internet clients will actually hit. Empty
        # setting → reuse the internal client (MinIO-internal URLs, as before).
        self._presign_client = self._client
        if settings.s3_public_endpoint:
            self._presign_client = boto3.client(
                "s3",
                endpoint_url=settings.s3_public_endpoint,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
                region_name=settings.s3_region,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                ),
            )

    def _ping_sync(self) -> bool:
        try:
            self._client.list_buckets()
            return True
        except Exception:  # noqa: BLE001 — readiness must never raise.
            log.warning("storage_ping_failed")
            return False

    async def ping(self) -> bool:
        return await run_in_threadpool(self._ping_sync)

    async def presign_upload(
        self, key: str, content_type: str, expires_in: int
    ) -> str:
        # Signing is local (no network), so no threadpool is needed. Pinning
        # ContentType makes the client send a matching header or the PUT fails.
        return self._presign_client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires_in,
        )

    async def presign_download(self, key: str, expires_in: int) -> str:
        return self._presign_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key},
            ExpiresIn=expires_in,
        )

    def _stat_sync(self, key: str) -> ObjectInfo:
        try:
            resp = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _MISSING_CODES:
                raise NotFoundError("Object not found.") from exc
            raise
        return ObjectInfo(
            key=key,
            size=int(resp.get("ContentLength", 0)),
            content_type=resp.get("ContentType"),
        )

    async def stat_object(self, key: str) -> ObjectInfo:
        return await run_in_threadpool(self._stat_sync, key)

    def _delete_sync(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    async def delete(self, key: str) -> None:
        await run_in_threadpool(self._delete_sync, key)

    def _get_bytes_sync(self, key: str) -> bytes:
        try:
            resp = self._client.get_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _MISSING_CODES:
                raise NotFoundError("Object not found.") from exc
            raise
        return resp["Body"].read()

    async def get_bytes(self, key: str) -> bytes:
        return await run_in_threadpool(self._get_bytes_sync, key)


# Process-wide singleton, configured at startup.
_storage: S3Storage | None = None


def configure(settings: Settings) -> None:
    global _storage
    _storage = S3Storage(settings)
    log.info("storage_client_initialized", extra={"bucket": settings.s3_bucket})


def get_storage() -> ObjectStorage:
    if _storage is None:
        raise RuntimeError("Storage client is not initialized.")
    return _storage


async def ping() -> bool:
    if _storage is None:
        return False
    return await _storage.ping()
