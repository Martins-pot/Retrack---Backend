"""Unit tests for account export and deletion (no Docker)."""

from __future__ import annotations

import pytest

from app.core.errors import NotFoundError
from app.models.receipt import Receipt
from app.models.user import User
from app.services.account_service import AccountService


class FakeUsers:
    def __init__(self, user):
        self._user = user

    async def get_by_id(self, user_id):
        return self._user if self._user and self._user.id == user_id else None


class FakeReceipts:
    def __init__(self, rows):
        self._rows = rows

    async def list(self, user_id, *, limit, **filters):
        return [r for r in self._rows if r.user_id == user_id][:limit]


class FakeAccountRepo:
    def __init__(self, keys):
        self._keys = keys
        self.purged = None

    async def collect_object_keys(self, user_id):
        return list(self._keys)

    async def purge_user(self, user_id):
        self.purged = user_id
        return {"receipts": len(self._keys), "users": 1}


class FakeUploads:
    def __init__(self):
        self.deleted = []

    async def delete(self, key):
        self.deleted.append(key)


def _user():
    return User(id="u1", email="a@b.com", password_hash="secret-hash")


async def test_export_returns_profile_without_password_and_receipts():
    user = _user()
    receipts = [
        Receipt(user_id="u1", object_key="k1", merchant="Cafe", total_minor=5000),
        Receipt(user_id="u1", object_key="k2", merchant="Shop", total_minor=9000),
    ]
    service = AccountService(
        FakeUsers(user), FakeReceipts(receipts), FakeAccountRepo([]), FakeUploads()
    )
    export = await service.export("u1")
    assert export.user.email == "a@b.com"
    assert not hasattr(export.user, "password_hash")
    assert {r.merchant for r in export.receipts} == {"Cafe", "Shop"}


async def test_export_missing_user_raises():
    service = AccountService(
        FakeUsers(None), FakeReceipts([]), FakeAccountRepo([]), FakeUploads()
    )
    with pytest.raises(NotFoundError):
        await service.export("ghost")


async def test_delete_purges_data_and_removes_objects():
    user = _user()
    account_repo = FakeAccountRepo(["k1", "k2"])
    uploads = FakeUploads()
    service = AccountService(FakeUsers(user), FakeReceipts([]), account_repo, uploads)
    counts = await service.delete("u1")
    assert account_repo.purged == "u1"
    assert uploads.deleted == ["k1", "k2"]
    assert counts["users"] == 1


async def test_delete_missing_user_raises():
    service = AccountService(
        FakeUsers(None), FakeReceipts([]), FakeAccountRepo([]), FakeUploads()
    )
    with pytest.raises(NotFoundError):
        await service.delete("ghost")
