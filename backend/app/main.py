"""Application factory.

Wires the cross-cutting concerns once: logging, request-id + access logging
middleware, security headers, CORS, the exception handlers (error envelope),
the dependency lifespan (Mongo + storage clients), and the versioned router
mount.

Nothing here contains business logic — it is the composition root.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1 import api_router
from app.core import db
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger, request_id_ctx
from app.core.rate_limit import register_rate_limiting
from app.core.security_headers import SecurityHeadersMiddleware
from app.storage import s3_storage

log = get_logger("app.http")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = get_settings()
    configure_logging(settings.log_level)
    log.info("startup", extra={"env": settings.app_env, "version": __version__})
    await db.connect(settings)
    s3_storage.configure(settings)
    try:
        yield
    finally:
        await db.disconnect()
        log.info("shutdown")


def create_app() -> FastAPI:
    settings = get_settings()
    # Hide interactive docs in production.
    docs = None if settings.is_prod else "/docs"
    redoc = None if settings.is_prod else "/redoc"

    app = FastAPI(
        title="Receipt Scanner API",
        version=__version__,
        description=(
            "Backend for the Receipt Scanner & Expense Tracker. Upload a receipt "
            "image, OCR extracts the merchant, total, currency, and date "
            "asynchronously, and you can search, filter, and roll up spend. "
            "All endpoints are scoped to the authenticated user."
        ),
        openapi_tags=[
            {"name": "health", "description": "Liveness and readiness probes."},
            {"name": "auth", "description": "Registration, login, tokens, password reset."},
            {"name": "uploads", "description": "Presigned upload tickets for receipt images."},
            {"name": "receipts", "description": "Receipt CRUD, search/filter, and OCR reprocess."},
            {"name": "analytics", "description": "Spend rollups grouped per currency."},
            {"name": "account", "description": "Profile, full data export, and account deletion."},
        ],
        docs_url=docs,
        redoc_url=redoc,
        lifespan=lifespan,
    )

    app.add_middleware(SecurityHeadersMiddleware, hsts_enabled=settings.hsts_enabled)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        # Honour an inbound id (from the proxy) or mint one; echo it back.
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = rid
        # Structured access log (skip noisy health polls at INFO).
        if request.url.path != f"{settings.api_v1_prefix}/health":
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "latency_ms": elapsed_ms,
                    "request_id": rid,
                },
            )
        return response

    register_exception_handlers(app)
    register_rate_limiting(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
