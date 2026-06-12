"""Rate limiting (slowapi).

Defined in its own module so both the app factory and the routers can import the
single shared ``limiter`` without a circular import. In-memory storage for MVP;
swap ``storage_uri`` for Redis when running multiple API replicas.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.config import get_settings
from app.core.logging import request_id_ctx

limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")


def login_rate_limit() -> str:
    """Dynamic limit read per request, so config/tests can vary it."""
    return get_settings().login_rate_limit


async def _handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={
            "error": {
                "code": "rate_limited",
                "message": "Too many requests. Please slow down.",
                "request_id": request_id_ctx.get() or None,
            }
        },
    )


def register_rate_limiting(app: FastAPI) -> None:
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _handler)
