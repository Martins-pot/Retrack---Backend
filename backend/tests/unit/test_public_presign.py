"""Presigned URLs must point at the public endpoint when one is configured.

generate_presigned_url is local signing — no network — so these run offline.
"""

import asyncio

from app.core.config import Settings
from app.storage.s3_storage import S3Storage

KEY = "receipts/user123/2026/06/abcdef.jpg"


def _settings(public: str) -> Settings:
    return Settings(app_env="local", s3_public_endpoint=public)


def test_presign_upload_uses_public_endpoint_when_configured():
    storage = S3Storage(_settings("https://public.example.com"))
    url = asyncio.run(storage.presign_upload(KEY, "image/jpeg", 900))
    path = url.split("?")[0]
    assert path.startswith("https://public.example.com/")
    # path-style: /<bucket>/<key> → /receipts/receipts/…
    assert path.endswith(f"/receipts/{KEY}")


def test_presign_download_uses_public_endpoint_when_configured():
    storage = S3Storage(_settings("https://public.example.com"))
    url = asyncio.run(storage.presign_download(KEY, 900))
    assert url.split("?")[0].startswith("https://public.example.com/")


def test_presign_falls_back_to_internal_endpoint_when_unset():
    settings = _settings("")
    storage = S3Storage(settings)
    url = asyncio.run(storage.presign_upload(KEY, "image/jpeg", 900))
    assert url.startswith(settings.s3_endpoint)
