"""Migration 001 — baseline indexes.

Delegates to the single source of truth in ``app.core.indexes``. Future days
add numbered migrations; a runner will invoke each ``run`` in order. Idempotent.
"""

from __future__ import annotations

from app.core.indexes import ensure_indexes


async def run(db) -> dict[str, list[str]]:
    return await ensure_indexes(db)
