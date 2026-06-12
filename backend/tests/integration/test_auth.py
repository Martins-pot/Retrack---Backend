"""Integration tests for auth over the HTTP layer (register/verify/login/me).

Drives the real app (router -> service -> repo -> Mongo) via an ASGI transport,
with the email sender replaced by an in-memory fake. Requires Docker; skipped
otherwise.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.container import get_auth_service, get_user_repo
from app.core.indexes import ensure_indexes
from app.main import create_app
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


async def test_login_success_returns_tokens(ctx):
    client, email, _db = ctx
    await client.post(
        "/api/v1/auth/register",
        json={"email": "login@example.com", "password": "sup3rsecret"},
    )
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")

    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "login@example.com", "password": "sup3rsecret"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]
    assert body["expires_in"] == 900
    assert body["user"]["email"] == "login@example.com"
    assert "password_hash" not in body["user"]


async def test_login_wrong_password_returns_401(ctx):
    client, email, _db = ctx
    await client.post(
        "/api/v1/auth/register",
        json={"email": "wp@example.com", "password": "sup3rsecret"},
    )
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")

    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "wp@example.com", "password": "wrong-password-1"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


async def test_login_unverified_returns_403(ctx):
    client, _email, _db = ctx
    await client.post(
        "/api/v1/auth/register",
        json={"email": "unverified@example.com", "password": "sup3rsecret"},
    )
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "unverified@example.com", "password": "sup3rsecret"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


async def test_login_unknown_email_returns_401(ctx):
    client, _email, _db = ctx
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "sup3rsecret"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


async def test_me_with_token(ctx):
    client, email, _db = ctx
    await client.post(
        "/api/v1/auth/register",
        json={"email": "me@example.com", "password": "sup3rsecret"},
    )
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "me@example.com", "password": "sup3rsecret"},
    )
    access = login.json()["access_token"]

    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}
    )
    assert resp.status_code == 200
    assert resp.json()["email"] == "me@example.com"


async def test_me_without_token_returns_401(ctx):
    client, _email, _db = ctx
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


async def test_me_with_bad_token_returns_401(ctx):
    client, _email, _db = ctx
    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert resp.status_code == 401


async def test_login_rate_limited_returns_429(ctx, monkeypatch):
    client, email, _db = ctx
    monkeypatch.setattr(get_settings(), "login_rate_limit", "3/minute")

    await client.post(
        "/api/v1/auth/register",
        json={"email": "rl@example.com", "password": "sup3rsecret"},
    )
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")

    statuses = []
    for _ in range(4):
        r = await client.post(
            "/api/v1/auth/login",
            json={"email": "rl@example.com", "password": "sup3rsecret"},
        )
        statuses.append(r.status_code)
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3] == 429
