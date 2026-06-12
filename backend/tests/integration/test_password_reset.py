"""Integration tests for password reset + the audit trail.

Drives the real app (router -> service -> repo -> Mongo) over an ASGI transport
with an in-memory email sender, and wires the password-reset and audit
repositories into the service. Requires Docker; skipped otherwise.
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
from app.core.indexes import AUDIT_LOGS, ensure_indexes
from app.core.security import generate_refresh_token, hash_token
from app.main import create_app
from app.models.password_reset import PasswordResetToken
from app.notifications.email import EmailSender
from app.repositories.audit_log_repo import AuditLogRepository
from app.repositories.password_reset_repo import PasswordResetRepository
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
    service = AuthService(
        users,
        RefreshTokenRepository(database),
        email,
        get_settings(),
        password_resets=PasswordResetRepository(database),
        audit=AuditLogRepository(database),
    )

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: service
    app.dependency_overrides[get_user_repo] = lambda: users

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, email, database
    await mongo.drop_database(name)
    mongo.close()


async def _register_verify(client, email, addr, pw="sup3rsecret"):
    await client.post("/api/v1/auth/register", json={"email": addr, "password": pw})
    token = re.search(r"token=(\S+)", email.sent[-1]["text"]).group(1)
    await client.get(f"/api/v1/auth/verify?token={token}")


async def _login(client, addr, pw="sup3rsecret"):
    resp = await client.post(
        "/api/v1/auth/login", json={"email": addr, "password": pw}
    )
    return resp


def _reset_token_from_email(email):
    # The reset email links to /reset-password?token=...
    for msg in reversed(email.sent):
        if "reset" in msg["subject"].lower():
            return re.search(r"token=(\S+)", msg["text"]).group(1)
    return None


async def test_forgot_for_unknown_email_returns_202_without_token(ctx):
    client, email, _db = ctx
    resp = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "ghost@example.com"}
    )
    assert resp.status_code == 202
    assert _reset_token_from_email(email) is None


async def test_forgot_for_unverified_user_mints_no_token(ctx):
    client, email, db = ctx
    await client.post(
        "/api/v1/auth/register",
        json={"email": "unverified@example.com", "password": "sup3rsecret"},
    )
    resp = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "unverified@example.com"}
    )
    assert resp.status_code == 202
    assert _reset_token_from_email(email) is None
    assert await db["password_reset_tokens"].count_documents({}) == 0


async def test_reset_changes_password_and_revokes_all_sessions(ctx):
    client, email, _db = ctx
    await _register_verify(client, email, "reset@example.com")
    login0 = await _login(client, "reset@example.com")
    a0 = login0.json()["access_token"]
    r0 = login0.json()["refresh_token"]

    forgot = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "reset@example.com"}
    )
    assert forgot.status_code == 202
    reset_token = _reset_token_from_email(email)
    assert reset_token is not None

    done = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "br4ndNewPass"},
    )
    assert done.status_code == 200

    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {a0}"}
    )
    assert me.status_code == 401
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": r0}
    )
    assert refreshed.status_code == 401
    assert (await _login(client, "reset@example.com", "sup3rsecret")).status_code == 401
    assert (await _login(client, "reset@example.com", "br4ndNewPass")).status_code == 200


async def test_reset_token_is_single_use(ctx):
    client, email, _db = ctx
    await _register_verify(client, email, "single@example.com")
    await client.post(
        "/api/v1/auth/password/forgot", json={"email": "single@example.com"}
    )
    reset_token = _reset_token_from_email(email)

    first = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "fr3shPassword"},
    )
    assert first.status_code == 200

    second = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "an0therPassword"},
    )
    assert second.status_code == 422
    assert second.json()["error"]["code"] == "validation_error"


async def test_reset_with_invalid_token_returns_422(ctx):
    client, _email, _db = ctx
    resp = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": "not-real", "new_password": "wh4teverPass"},
    )
    assert resp.status_code == 422


async def test_reset_with_expired_token_returns_422(ctx):
    client, email, db = ctx
    await _register_verify(client, email, "expired-reset@example.com")
    user = await UserRepository(db).get_by_email("expired-reset@example.com")

    raw = generate_refresh_token()
    await PasswordResetRepository(db).create(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(raw),
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
        )
    )
    resp = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": raw, "new_password": "exp1redReset"},
    )
    assert resp.status_code == 422


async def test_audit_trail_records_security_events(ctx):
    client, email, db = ctx
    await _register_verify(client, email, "audit@example.com")
    await _login(client, "audit@example.com")
    await client.post(
        "/api/v1/auth/password/forgot", json={"email": "audit@example.com"}
    )
    reset_token = _reset_token_from_email(email)
    await client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "aud1tNewPass"},
    )

    events = await db[AUDIT_LOGS].distinct("event")
    assert "auth.user_registered" in events
    assert "auth.login_succeeded" in events
    assert "password.reset_requested" in events
    assert "password.reset_completed" in events
