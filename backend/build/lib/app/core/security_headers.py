"""Security-headers middleware.

Adds a conservative set of hardening headers to every response. The API only
ever returns JSON, so the CSP is deliberately strict (``default-src 'none'``)
and framing is denied outright. HSTS is opt-in (TLS-only) via settings.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_STATIC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "X-Permitted-Cross-Domain-Policies": "none",
}
_HSTS = "max-age=63072000; includeSubDomains"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, hsts_enabled: bool = False) -> None:
        super().__init__(app)
        self._hsts_enabled = hsts_enabled

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        for key, value in _STATIC_HEADERS.items():
            response.headers.setdefault(key, value)
        if self._hsts_enabled:
            response.headers.setdefault("Strict-Transport-Security", _HSTS)
        return response
