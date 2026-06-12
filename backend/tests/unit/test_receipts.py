"""Unit + HTTP tests for the receipt layer (no Docker).

Covers the request fingerprint, the idempotency flows (sequential replay,
body-mismatch conflict, concurrent-claim race), phantom-object rejection,
sticky-field updates, per-user scoping, soft delete, and every endpoint with a
real JWT (repos + storage faked).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.container import get_receipt_service, get_user_repo
from app.core.errors import ConflictError, NotFoundError
from app.core.security import create_access_token
from app.main import create_app
from app.models.idempotency import IdempotencyKey
from app.models.receipt import Receipt
from app.models.user import User
from app.services.receipt_service import ReceiptService, fingerprint
from app.storage.base import ObjectInfo


class FakeReceiptRepo:
    def __init__(self) -> None:
        self.store: dict[str, Receipt] = {}

    async def create(self, receipt: Receipt) -> Receipt:
        self.store[receipt.id] = receipt
        return receipt

    async def get(self, user_id, receipt_id):
        r = self.store.get(receipt_id)
        if r and r.user_id == user_id and r.deleted_at is None:
            return r
        return None

    async def list(self, user_id, *, limit, offset=0, status=None, **filters):
        q = filters.get("q")
        category = filters.get("category")
        rows = [
            r
            for r in self.store.values()
            if r.user_id == user_id
            and r.deleted_at is None
            and (status is None or r.status == status)
            and (category is None or r.category == category)
            and (q is None or (r.merchant and q.lower() in r.merchant.lower()))
        ]
        rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return rows[offset : offset + limit]

    async def update(self, user_id, receipt_id, changes):
        r = await self.get(user_id, receipt_id)
        if r is None:
            return None
        updated = r.model_copy(
            update={**changes, "version": r.version + 1, "updated_at": datetime.now(UTC)}
        )
        self.store[receipt_id] = updated
        return updated

    async def soft_delete(self, user_id, receipt_id):
        r = await self.get(user_id, receipt_id)
        if r is None:
            return None
        updated = r.model_copy(
            update={"deleted_at": datetime.now(UTC), "version": r.version + 1}
        )
        self.store[receipt_id] = updated
        return updated


class FakeIdem:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], IdempotencyKey] = {}

    async def get(self, user_id, key):
        return self.store.get((user_id, key))

    async def try_create(self, rec: IdempotencyKey) -> bool:
        k = (rec.user_id, rec.key)
        if k in self.store:
            return False
        self.store[k] = rec
        return True

    async def delete(self, idem_id):
        for k, v in list(self.store.items()):
            if v.id == idem_id:
                del self.store[k]


class FakeUploads:
    def __init__(self) -> None:
        self.objects = {"obj-key": ObjectInfo("obj-key", 1234, "image/jpeg")}
        self.deleted: list[str] = []

    async def verify_object(self, key) -> ObjectInfo:
        if key not in self.objects:
            raise NotFoundError("Object not found.")
        return self.objects[key]

    async def download_url(self, key) -> str:
        return f"https://dl.local/{key}"

    async def delete(self, key) -> None:
        self.deleted.append(key)


def _svc(receipts=None, idem=None, uploads=None):
    return ReceiptService(
        receipts or FakeReceiptRepo(),
        idem or FakeIdem(),
        uploads or FakeUploads(),
        get_settings(),
    )


def test_fingerprint_is_order_independent_and_distinguishes_bodies():
    a = fingerprint({"object_key": "k", "merchant": "X", "total_minor": 100})
    b = fingerprint({"total_minor": 100, "merchant": "X", "object_key": "k"})
    c = fingerprint({"object_key": "k", "merchant": "Y", "total_minor": 100})
    assert a == b
    assert a != c


async def test_create_persists_and_pulls_object_metadata():
    svc = _svc()
    receipt, replayed = await svc.create(
        "u1", {"object_key": "obj-key", "merchant": "Cafe", "total_minor": 500}
    )
    assert replayed is False
    assert receipt.merchant == "Cafe" and receipt.total_minor == 500
    assert receipt.content_type == "image/jpeg" and receipt.file_size == 1234
    assert receipt.status == "uploaded"


async def test_create_rejects_phantom_object():
    svc = _svc()
    with pytest.raises(NotFoundError):
        await svc.create("u1", {"object_key": "does-not-exist"})


async def test_idempotent_replay_returns_same_receipt():
    svc = _svc()
    payload = {"object_key": "obj-key", "merchant": "Cafe"}
    first, r1 = await svc.create("u1", payload, idempotency_key="K1")
    second, r2 = await svc.create("u1", payload, idempotency_key="K1")
    assert r1 is False and r2 is True
    assert first.id == second.id


async def test_idempotency_key_reuse_with_different_body_conflicts():
    svc = _svc()
    await svc.create("u1", {"object_key": "obj-key", "merchant": "A"}, idempotency_key="K2")
    with pytest.raises(ConflictError):
        await svc.create(
            "u1", {"object_key": "obj-key", "merchant": "B"}, idempotency_key="K2"
        )


async def test_concurrent_claim_loser_returns_winner_without_duplicate():
    receipts = FakeReceiptRepo()
    winner = Receipt(user_id="u1", object_key="obj-key", merchant="Cafe")
    await receipts.create(winner)
    payload = {"object_key": "obj-key", "merchant": "Cafe"}

    class RaceIdem:
        def __init__(self):
            self.calls = 0
            self.rec = IdempotencyKey(
                user_id="u1",
                key="K3",
                request_hash=fingerprint(payload),
                receipt_id=winner.id,
                expires_at=datetime.now(UTC),
            )

        async def get(self, user_id, key):
            self.calls += 1
            return None if self.calls == 1 else self.rec

        async def try_create(self, rec):
            return False

        async def delete(self, idem_id):
            pass

    svc = _svc(receipts=receipts, idem=RaceIdem())
    got, replayed = await svc.create("u1", payload, idempotency_key="K3")
    assert replayed is True
    assert got.id == winner.id
    assert len(receipts.store) == 1


async def test_get_is_scoped_to_owner():
    receipts = FakeReceiptRepo()
    svc = _svc(receipts=receipts)
    owned, _ = await svc.create("owner", {"object_key": "obj-key"})
    with pytest.raises(NotFoundError):
        await svc.get("intruder", owned.id)


async def test_list_paginates_with_has_more():
    receipts = FakeReceiptRepo()
    svc = _svc(receipts=receipts)
    for _ in range(3):
        await svc.create("u1", {"object_key": "obj-key"})
    page1 = await svc.list("u1", limit=2, offset=0)
    page2 = await svc.list("u1", limit=2, offset=2)
    assert len(page1.items) == 2 and page1.has_more is True
    assert len(page2.items) == 1 and page2.has_more is False
    ids = {r.id for r in page1.items} | {r.id for r in page2.items}
    assert len(ids) == 3


async def test_update_marks_content_fields_sticky_but_not_status():
    svc = _svc()
    receipt, _ = await svc.create("u1", {"object_key": "obj-key"})
    updated = await svc.update("u1", receipt.id, {"merchant": "New", "status": "completed"})
    assert updated.merchant == "New" and updated.status == "completed"
    assert "merchant" in updated.user_overridden_fields
    assert "status" not in updated.user_overridden_fields
    assert updated.version == receipt.version + 1


async def test_delete_soft_deletes_and_purges_object():
    receipts = FakeReceiptRepo()
    uploads = FakeUploads()
    svc = _svc(receipts=receipts, uploads=uploads)
    receipt, _ = await svc.create("u1", {"object_key": "obj-key"})
    await svc.delete("u1", receipt.id)
    assert "obj-key" in uploads.deleted
    with pytest.raises(NotFoundError):
        await svc.get("u1", receipt.id)


async def test_download_url_requires_owned_receipt():
    svc = _svc()
    receipt, _ = await svc.create("u1", {"object_key": "obj-key"})
    url = await svc.download_url("u1", receipt.id)
    assert url == "https://dl.local/obj-key"
    with pytest.raises(NotFoundError):
        await svc.download_url("intruder", receipt.id)


def _app():
    users = {
        "u-a": User(id="u-a", email="a@example.com", password_hash="x", email_verified=True),
        "u-b": User(id="u-b", email="b@example.com", password_hash="x", email_verified=True),
    }
    svc = _svc()

    class FakeUsers:
        async def get_by_id(self, uid):
            return users.get(uid)

    app = create_app()
    app.dependency_overrides[get_receipt_service] = lambda: svc
    app.dependency_overrides[get_user_repo] = lambda: FakeUsers()

    def token(uid):
        return create_access_token(
            user_id=uid, email_verified=True, token_version=0, settings=get_settings()
        )

    return app, token


async def test_http_create_requires_auth():
    app, _token = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/receipts", json={"object_key": "obj-key"})
    assert r.status_code == 401


async def test_http_create_list_get_patch_delete_flow():
    app, token = _app()
    auth = {"Authorization": f"Bearer {token('u-a')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        created = await c.post(
            "/api/v1/receipts",
            json={"object_key": "obj-key", "merchant": "Cafe", "total_minor": 900},
            headers=auth,
        )
        assert created.status_code == 201
        rid = created.json()["id"]

        listing = await c.get("/api/v1/receipts", headers=auth)
        assert listing.status_code == 200
        assert listing.json()["items"][0]["id"] == rid
        assert listing.json()["has_more"] is False

        one = await c.get(f"/api/v1/receipts/{rid}", headers=auth)
        assert one.status_code == 200 and one.json()["merchant"] == "Cafe"

        patched = await c.patch(
            f"/api/v1/receipts/{rid}", json={"category": "Food"}, headers=auth
        )
        assert patched.status_code == 200
        assert patched.json()["category"] == "Food"
        assert "category" in patched.json()["user_overridden_fields"]

        dl = await c.get(f"/api/v1/receipts/{rid}/download-url", headers=auth)
        assert dl.status_code == 200 and dl.json()["download_url"].startswith("https://")

        gone = await c.delete(f"/api/v1/receipts/{rid}", headers=auth)
        assert gone.status_code == 204
        after = await c.get(f"/api/v1/receipts/{rid}", headers=auth)
        assert after.status_code == 404


async def test_http_idempotent_create_returns_200_on_replay():
    app, token = _app()
    auth = {"Authorization": f"Bearer {token('u-a')}", "Idempotency-Key": "abc-123"}
    body = {"object_key": "obj-key", "merchant": "Cafe"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        first = await c.post("/api/v1/receipts", json=body, headers=auth)
        second = await c.post("/api/v1/receipts", json=body, headers=auth)
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


async def test_http_receipts_are_scoped_per_user():
    app, token = _app()
    a_auth = {"Authorization": f"Bearer {token('u-a')}"}
    b_auth = {"Authorization": f"Bearer {token('u-b')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        created = await c.post(
            "/api/v1/receipts", json={"object_key": "obj-key"}, headers=a_auth
        )
        rid = created.json()["id"]
        cross = await c.get(f"/api/v1/receipts/{rid}", headers=b_auth)
        assert cross.status_code == 404
        b_list = await c.get("/api/v1/receipts", headers=b_auth)
        assert b_list.json()["items"] == []
