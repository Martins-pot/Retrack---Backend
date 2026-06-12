"""Unit tests for the security-headers middleware (no DB / no Docker).

Hits an unknown route so the request never touches Mongo; the middleware still
decorates the 404 response on the way out.
"""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_security_headers_present_on_every_response():
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/definitely-not-a-route")

    assert resp.status_code == 404
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    assert resp.headers["x-permitted-cross-domain-policies"] == "none"


async def test_hsts_absent_when_disabled_locally():
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/definitely-not-a-route")

    # HSTS is opt-in (TLS-only); the local default leaves it off.
    assert "strict-transport-security" not in resp.headers
