"""MongoDB connection lifecycle.

Motor (async) client created on startup, closed on shutdown. ``ping`` is a
cheap reachability probe used by the readiness check. The full repository layer
arrives on Day 2; this module only owns the connection.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("app.db")

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


async def connect(settings: Settings) -> None:
    global _client, _db
    _client = AsyncIOMotorClient(
        settings.mongo_uri,
        serverSelectionTimeoutMS=settings.mongo_timeout_ms,
        uuidRepresentation="standard",
        tz_aware=True,
    )
    _db = _client[settings.mongo_db]
    log.info("mongo_client_initialized", extra={"db": settings.mongo_db})


async def disconnect() -> None:
    global _client, _db
    if _client is not None:
        _client.close()
        _client = None
        _db = None
        log.info("mongo_client_closed")


def get_db() -> AsyncIOMotorDatabase:
    if _db is None:
        raise RuntimeError("Mongo client is not initialized.")
    return _db


async def ping() -> bool:
    """Return True iff the server answers an admin ping."""
    if _client is None:
        return False
    try:
        await _client.admin.command("ping")
        return True
    except Exception:  # noqa: BLE001 — readiness must never raise.
        log.warning("mongo_ping_failed")
        return False
