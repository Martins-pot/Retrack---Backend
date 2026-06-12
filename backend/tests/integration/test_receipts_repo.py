"""Integration tests for receipts against real Mongo.

Exercises the user-scoped repository, the unique idempotency index, and the full
CRUD flow over HTTP (router -> service -> repo -> Mongo). Storage is faked so no
MinIO is needed. Requires Docker; skipped otherwise.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.container import get_receipt_service, get_user_repo
from app.core.indexes import ensure_indexes
from app.core.security import create_access_token
from app.models.user import User
from app.repositories.idempotency_repo import IdempotencyRepository
from app.repositories.receipt_repo import ReceiptRepository
from app.services.receipt_service import ReceiptService
from app.storage.base import ObjectInfo


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode
            == 0
        )
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _docker_available(), reason="Docker daemon not available"
)


class FakeUploads:
    def __init__(self) -> None:
        self.objects = {"obj-key": ObjectInfo("obj-key", 1234, "image/jpeg")}
        self.deleted: list[str] = []

    async def verify_object(self, key) -> ObjectInfo:
        from app.core.errors import NotFoundError

        if key not in self.objects:
            raise NotFoundError("Object not found.")
        return self.objects[key]

    async def download_url(self, key) -> str:
        return f"https://dl.local/{key}"

    async def delete(self, key) -> None:
        self.deleted.append(key)


@pytest.fixture(scope="session")
def mongo_url():
    from testcontainers.mongodb import MongoDbContainer

    with MongoDbContainer("mongo:7") as mongo:
        yield mongo.get_connection_url()


@pytest_asyncio.fixture
async def ctx(mongo_url):
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.main import create_app

    mongo = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    database = mongo[name]
    await ensure_indexes(database)

    users = {
        "u-a": User(id="u-a", email="a@example.com", password_hash="x", email_verified=True),
        "u-b": User(id="u-b", email="b@example.com", password_hash="x", email_verified=True),
    }
    uploads = FakeUploads()
    service = ReceiptService(
        ReceiptRepository(database),
        IdempotencyRepository(database),
        uploads,
        get_settings(),
    )

    class FakeUsers:
        async def get_by_id(self, uid):
            return users.get(uid)

    app = create_app()
    app.dependency_overrides[get_receipt_service] = lambda: service
    app.dependency_overrides[get_user_repo] = lambda: FakeUsers()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, database, uploads
    await mongo.drop_database(name)
    mongo.close()


def _token(uid: str) -> str:
    return create_access_token(
        user_id=uid, email_verified=True, token_version=0, settings=get_settings()
    )


async def test_repo_crud_and_scoping_against_real_mongo(ctx):
    client, _db, uploads = ctx
    a = {"Authorization": f"Bearer {_token('u-a')}"}
    b = {"Authorization": f"Bearer {_token('u-b')}"}

    created = await client.post(
        "/api/v1/receipts",
        json={"object_key": "obj-key", "merchant": "Cafe", "total_minor": 750},
        headers=a,
    )
    assert created.status_code == 201
    rid = created.json()["id"]

    assert (await client.get(f"/api/v1/receipts/{rid}", headers=a)).status_code == 200
    assert (await client.get(f"/api/v1/receipts/{rid}", headers=b)).status_code == 404

    patched = await client.patch(
        f"/api/v1/receipts/{rid}", json={"merchant": "Cafe Noir"}, headers=a
    )
    assert patched.json()["merchant"] == "Cafe Noir"
    assert patched.json()["version"] == 2
    assert "merchant" in patched.json()["user_overridden_fields"]

    assert (await client.delete(f"/api/v1/receipts/{rid}", headers=a)).status_code == 204
    assert "obj-key" in uploads.deleted
    assert (await client.get(f"/api/v1/receipts/{rid}", headers=a)).status_code == 404


async def test_idempotency_index_dedupes_concurrent_creates(ctx):
    client, _db, _uploads = ctx
    headers = {"Authorization": f"Bearer {_token('u-a')}", "Idempotency-Key": "race-1"}
    body = {"object_key": "obj-key", "merchant": "Cafe"}

    import asyncio

    r1, r2 = await asyncio.gather(
        client.post("/api/v1/receipts", json=body, headers=headers),
        client.post("/api/v1/receipts", json=body, headers=headers),
    )
    ids = {r1.json()["id"], r2.json()["id"]}
    assert len(ids) == 1

    listing = await client.get(
        "/api/v1/receipts", headers={"Authorization": f"Bearer {_token('u-a')}"}
    )
    matching = [r for r in listing.json()["items"] if r["merchant"] == "Cafe"]
    assert len(matching) == 1


async def test_list_filters_by_status(ctx):
    client, _db, _uploads = ctx
    headers = {"Authorization": f"Bearer {_token('u-b')}"}
    created = await client.post(
        "/api/v1/receipts", json={"object_key": "obj-key"}, headers=headers
    )
    rid = created.json()["id"]
    await client.patch(
        f"/api/v1/receipts/{rid}", json={"status": "completed"}, headers=headers
    )

    done = await client.get("/api/v1/receipts?status=completed", headers=headers)
    assert any(r["id"] == rid for r in done.json()["items"])
    pending = await client.get("/api/v1/receipts?status=uploaded", headers=headers)
    assert all(r["id"] != rid for r in pending.json()["items"])
