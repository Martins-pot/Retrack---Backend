"""Liveness and readiness endpoints.

- ``GET /health``        — liveness: the process is up. No dependency calls.
- ``GET /health/ready``  — readiness: Mongo *and* storage are reachable.

Liveness decides whether to restart the pod; readiness decides whether to route
traffic. The dependency pings run concurrently, so probe latency is bounded by
the slowest dependency, not the sum.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response, status

from app import __version__
from app.core import db
from app.core.config import get_settings
from app.storage import s3_storage

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness probe")
async def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": __version__,
        "env": settings.app_env,
    }


@router.get("/health/ready", summary="Readiness probe")
async def ready(response: Response) -> dict[str, object]:
    mongo_ok, storage_ok = await asyncio.gather(db.ping(), s3_storage.ping())
    checks = {"mongo": mongo_ok, "storage": storage_ok}
    healthy = all(checks.values())
    response.status_code = (
        status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return {"status": "ready" if healthy else "degraded", "checks": checks}
