"""Tests for the health and readiness endpoints (deps monkeypatched)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.v1.routers import health
from app.main import create_app


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setattr("app.core.db.connect", _noop)
    monkeypatch.setattr("app.core.db.disconnect", _noop)
    monkeypatch.setattr("app.storage.s3_storage.configure", lambda *_: None)
    with TestClient(create_app()) as c:
        yield c


async def _noop(*_args, **_kwargs):
    return None


def test_liveness(client: TestClient):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "receipt-backend"
    assert "version" in body


def test_request_id_header_present(client: TestClient):
    r = client.get("/api/v1/health")
    assert r.headers.get("X-Request-ID")


def test_inbound_request_id_is_echoed(client: TestClient):
    r = client.get("/api/v1/health", headers={"X-Request-ID": "trace-123"})
    assert r.headers["X-Request-ID"] == "trace-123"


def test_readiness_all_up(client: TestClient, monkeypatch):
    monkeypatch.setattr(health.db, "ping", _true)
    monkeypatch.setattr(health.s3_storage, "ping", _true)
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ready", "checks": {"mongo": True, "storage": True}}


def test_readiness_storage_down_returns_503(client: TestClient, monkeypatch):
    monkeypatch.setattr(health.db, "ping", _true)
    monkeypatch.setattr(health.s3_storage, "ping", _false)
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {"mongo": True, "storage": False}


def test_readiness_mongo_down_returns_503(client: TestClient, monkeypatch):
    monkeypatch.setattr(health.db, "ping", _false)
    monkeypatch.setattr(health.s3_storage, "ping", _true)
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["mongo"] is False


async def _true() -> bool:
    return True


async def _false() -> bool:
    return False
