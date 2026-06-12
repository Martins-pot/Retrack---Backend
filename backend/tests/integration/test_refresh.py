"""Integration tests for refresh rotation, reuse detection, and logout.

Drives the real app (router -> service -> repo -> Mongo) over an ASGI transport
with an in-memory email sender. Requires Docker; skipped otherwise.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.container import get_auth_service, get_user_repo
from app.core.indexes import ensure_indexes
from app.core.security import generate_refresh_token, hash_token
from app.main import create_app
from app.models.refresh_token import RefreshToken
from app.notifications.email import EmailSender
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.user_repo import UserRepository
from app.services.auth_service import AuthService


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


class FakeEmailSender(EmailSender):
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, *, to, subject, html, text=None) -> None:
        self.sent.append({"to": to, "subject": subject, "html": html, "text": text})


@pytest.fixture(scope="session")
def mongo_url():
    from testcontainers.mongodb import MongoDbContainer

    with MongoDbContainer("mongo:7") as mongo:
        yield mongo.get_connection_url()


@pytest_asyncio.fixture
async def ctx(mongo_url):
    from motor.motor_asyncio import AsyncIOMotorClient

    mongo = AsyncIOMotorClient(mongo_url, uuidRepresentation="standard", tz_aware=True)
    name = "test_" + uuid.uuid4().hex[:8]
    database = mongo[name]
    await ensure_indexes(database)

    email = FakeEmailSender()
    users = UserRepository(database)
    service = AuthService(users, RefreshTokenRepository(database), email, get_settings())

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: service
    app.dependency_overrides[get_user_repo] = lambda: users

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, email, database
    await mongo.drop_database(name)
    mongo.close()


async def _login(client, email, addr, pw="sup3rsecret"):
    await client.post("/api/v1/auth/register", json={"email": addr, "password": pw})
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")
    resp = await client.post(
        "/api/v1/auth/login", json={"email": addr, "password": pw}
    )
    return resp.json()


async def test_refresh_rotates_and_new_access_works(ctx):
    client, email, _db = ctx
    tokens = await _login(client, email, "rotate@example.com")

    resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert resp.status_code == 200
    rotated = resp.json()
    assert rotated["refresh_token"] != tokens["refresh_token"]
    assert rotated["access_token"] != tokens["access_token"]

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {rotated['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "rotate@example.com"


async def test_reused_refresh_revokes_family_and_access(ctx):
    client, email, _db = ctx
    tokens = await _login(client, email, "reuse@example.com")
    r0 = tokens["refresh_token"]
    a0 = tokens["access_token"]

    first = await client.post("/api/v1/auth/refresh", json={"refresh_token": r0})
    assert first.status_code == 200
    r1 = first.json()["refresh_token"]

    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": r0})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "unauthorized"

    r1_again = await client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert r1_again.status_code == 401

    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {a0}"}
    )
    assert me.status_code == 401


async def test_logout_revokes_refresh(ctx):
    client, email, _db = ctx
    tokens = await _login(client, email, "logout@example.com")

    out = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]}
    )
    assert out.status_code == 204

    after = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert after.status_code == 401


async def test_logout_is_idempotent(ctx):
    client, _email, _db = ctx
    out = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": "never-existed"}
    )
    assert out.status_code == 204


async def test_refresh_with_invalid_token_returns_401(ctx):
    client, _email, _db = ctx
    resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": "not-a-real-token"}
    )
    assert resp.status_code == 401


async def test_refresh_with_expired_token_returns_401(ctx):
    client, email, db = ctx
    await _login(client, email, "expired@example.com")
    user = await UserRepository(db).get_by_email("expired@example.com")

    raw = generate_refresh_token()
    await RefreshTokenRepository(db).create(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw),
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
        )
    )
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": raw})
    assert resp.status_code == 401
