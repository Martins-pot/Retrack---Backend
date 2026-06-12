"""Unit + HTTP tests for the upload layer (no Docker).

Covers the guard rules, the per-user key scheme, offline presigned-URL signing,
the UploadService against a fake store, and the presign endpoint end-to-end with
a real JWT (storage faked).
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings
from app.core.container import get_upload_service, get_user_repo
from app.core.errors import NotFoundError, ValidationError
from app.core.security import create_access_token
from app.main import create_app
from app.models.user import User
from app.services.upload_service import (
    ALLOWED_CONTENT_TYPES,
    UploadService,
    build_object_key,
    validate_object_info,
    validate_upload_request,
)
from app.storage.base import ObjectInfo, ObjectStorage


def test_validate_upload_request_accepts_allowed_types():
    for ct in ALLOWED_CONTENT_TYPES:
        validate_upload_request(ct, 1024, 10_000)


def test_validate_upload_request_rejects_bad_type():
    with pytest.raises(ValidationError):
        validate_upload_request("application/zip", 1024, 10_000)


def test_validate_upload_request_rejects_zero_and_oversize():
    with pytest.raises(ValidationError):
        validate_upload_request("image/png", 0, 10_000)
    with pytest.raises(ValidationError):
        validate_upload_request("image/png", 10_001, 10_000)


def test_validate_object_info_rejects_oversize():
    info = ObjectInfo(key="k", size=10_001, content_type="image/png")
    with pytest.raises(ValidationError):
        validate_object_info(info, 10_000)


def test_build_object_key_is_per_user_with_correct_extension():
    key = build_object_key("user-123", "image/jpeg")
    assert key.startswith("receipts/user-123/")
    assert key.endswith(".jpg")


def test_build_object_key_is_unique():
    a = build_object_key("u", "application/pdf")
    b = build_object_key("u", "application/pdf")
    assert a != b and a.endswith(".pdf")


async def test_s3_presign_urls_are_signed_offline():
    from app.storage.s3_storage import S3Storage

    storage = S3Storage(Settings(s3_endpoint="http://minio:9000", s3_bucket="receipts"))
    put = await storage.presign_upload("receipts/u/x.jpg", "image/jpeg", 900)
    get = await storage.presign_download("receipts/u/x.jpg", 900)
    assert "/receipts/receipts/u/x.jpg" in put  # path-style addressing
    assert "X-Amz-Signature" in put and "X-Amz-Expires=900" in put
    assert "content-type" in put.lower()  # content-type is a signed header
    assert "X-Amz-Signature" in get


class FakeStorage(ObjectStorage):
    def __init__(self) -> None:
        self.objects: dict[str, tuple[int, str]] = {}
        self.deleted: list[str] = []

    async def ping(self) -> bool:
        return True

    async def presign_upload(self, key, content_type, expires_in) -> str:
        return f"https://fake.local/{key}?ct={content_type}&e={expires_in}"

    async def presign_download(self, key, expires_in) -> str:
        return f"https://fake.local/{key}?download&e={expires_in}"

    async def stat_object(self, key) -> ObjectInfo:
        if key not in self.objects:
            raise NotFoundError("Object not found.")
        size, ct = self.objects[key]
        return ObjectInfo(key=key, size=size, content_type=ct)

    async def delete(self, key) -> None:
        self.deleted.append(key)
        self.objects.pop(key, None)

    async def get_bytes(self, key) -> bytes:
        return b""


async def test_create_upload_ticket_validates_and_returns_key():
    storage = FakeStorage()
    svc = UploadService(storage, get_settings())
    ticket = await svc.create_upload_ticket("user-1", "image/png", 2048)
    assert ticket.key.startswith("receipts/user-1/") and ticket.key.endswith(".png")
    assert ticket.upload_url.startswith("https://fake.local/")
    assert ticket.max_bytes == get_settings().s3_max_upload_bytes


async def test_verify_object_happy_and_oversize_and_missing():
    storage = FakeStorage()
    svc = UploadService(storage, Settings(s3_max_upload_bytes=100))
    storage.objects["ok"] = (50, "image/png")
    info = await svc.verify_object("ok")
    assert info.size == 50

    storage.objects["big"] = (500, "image/png")
    with pytest.raises(ValidationError):
        await svc.verify_object("big")

    with pytest.raises(NotFoundError):
        await svc.verify_object("nope")


def _app_with_fake_storage():
    user = User(id="u-http", email="up@example.com", password_hash="x", email_verified=True)
    svc = UploadService(FakeStorage(), get_settings())

    class FakeUsers:
        async def get_by_id(self, uid):
            return user if uid == user.id else None

    app = create_app()
    app.dependency_overrides[get_upload_service] = lambda: svc
    app.dependency_overrides[get_user_repo] = lambda: FakeUsers()
    token = create_access_token(
        user_id=user.id, email_verified=True, token_version=0, settings=get_settings()
    )
    return app, token


async def test_presign_endpoint_requires_auth():
    app, _token = _app_with_fake_storage()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(
            "/api/v1/uploads/presign",
            json={"content_type": "image/png", "size": 1024},
        )
    assert r.status_code == 401


async def test_presign_endpoint_returns_ticket():
    app, token = _app_with_fake_storage()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(
            "/api/v1/uploads/presign",
            json={"content_type": "image/jpeg", "size": 4096},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["key"].startswith("receipts/u-http/") and body["key"].endswith(".jpg")
    assert body["method"] == "PUT"
    assert body["headers"]["Content-Type"] == "image/jpeg"
    assert body["upload_url"].startswith("https://fake.local/")


async def test_presign_endpoint_rejects_bad_type():
    app, token = _app_with_fake_storage()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(
            "/api/v1/uploads/presign",
            json={"content_type": "application/zip", "size": 4096},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"
