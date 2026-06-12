"""Unit tests for the exception handlers / error envelope."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
    register_exception_handlers,
)


def _client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    class Body(BaseModel):
        amount: int

    @app.get("/not-found")
    async def _nf():
        raise NotFoundError("No such receipt", details={"id": "abc"})

    @app.get("/conflict")
    async def _cf():
        raise ConflictError()

    @app.get("/down")
    async def _down():
        raise ServiceUnavailableError(details={"mongo": False})

    @app.get("/validation")
    async def _v():
        raise ValidationError("bad", details=[{"field": "x"}])

    @app.get("/boom")
    async def _boom():
        raise RuntimeError("leak me if you dare")

    @app.post("/echo")
    async def _echo(body: Body):
        return {"amount": body.amount}

    return TestClient(app, raise_server_exceptions=False)


def test_not_found_envelope():
    r = _client().get("/not-found")
    assert r.status_code == 404
    err = r.json()["error"]
    assert err["code"] == "not_found"
    assert err["message"] == "No such receipt"
    assert err["details"] == {"id": "abc"}
    assert "request_id" in err


def test_conflict_uses_default_message():
    r = _client().get("/conflict")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"


def test_service_unavailable_carries_details():
    r = _client().get("/down")
    assert r.status_code == 503
    assert r.json()["error"]["details"] == {"mongo": False}


def test_validation_domain_error():
    r = _client().get("/validation")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_unexpected_error_does_not_leak():
    r = _client().get("/boom")
    assert r.status_code == 500
    body = r.json()["error"]
    assert body["code"] == "internal_error"
    assert "leak me" not in str(body)


def test_request_validation_error_envelope():
    r = _client().post("/echo", json={"amount": "not-an-int"})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert isinstance(err["details"], list)
