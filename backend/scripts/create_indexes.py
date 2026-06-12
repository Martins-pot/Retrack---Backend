"""Ensure all MongoDB indexes exist. Idempotent.

Local usage (compose Mongo, run from backend/ with the venv active):

    docker compose up -d mongo-init
    MONGO_URI="mongodb://localhost:27017/?directConnection=true" python scripts/create_indexes.py

``directConnection=true`` is needed from the host because the single-node
replica set advertises the in-container hostname ``mongo``.
"""

from __future__ import annotations

import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import get_settings
from app.core.indexes import ensure_indexes


async def main() -> None:
    settings = get_settings()
    client = AsyncIOMotorClient(
        settings.mongo_uri,
        serverSelectionTimeoutMS=settings.mongo_timeout_ms,
        uuidRepresentation="standard",
        tz_aware=True,
    )
    try:
        created = await ensure_indexes(client[settings.mongo_db])
        for collection, names in created.items():
            print(f"{collection}: {', '.join(names)}")
    finally:
        client.close()


if __name__ == "__main__":
    asyncio.run(main())
