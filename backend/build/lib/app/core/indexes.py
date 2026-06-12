"""MongoDB index definitions — the single source of truth.

``ensure_indexes`` is idempotent: re-running creates nothing new because each
index has a stable name + spec. The migration record and the CLI script both
delegate here, and the repositories import the collection-name constants from
this module so names never drift.
"""

from __future__ import annotations

USERS = "users"
REFRESH_TOKENS = "refresh_tokens"
PASSWORD_RESETS = "password_reset_tokens"
AUDIT_LOGS = "audit_logs"
RECEIPTS = "receipts"
IDEMPOTENCY_KEYS = "idempotency_keys"
JOBS = "jobs"


async def ensure_indexes(db) -> dict[str, list[str]]:
    created: dict[str, list[str]] = {}

    created[USERS] = [
        await db[USERS].create_index("email", unique=True, name="uq_email"),
    ]

    created[REFRESH_TOKENS] = [
        await db[REFRESH_TOKENS].create_index(
            "token_hash", unique=True, name="uq_token_hash"
        ),
        # TTL: Mongo deletes a refresh token once `expires_at` is in the past.
        await db[REFRESH_TOKENS].create_index(
            "expires_at", expireAfterSeconds=0, name="ttl_expires_at"
        ),
        await db[REFRESH_TOKENS].create_index("family_id", name="ix_family_id"),
    ]

    created[PASSWORD_RESETS] = [
        await db[PASSWORD_RESETS].create_index(
            "token_hash", unique=True, name="uq_reset_token_hash"
        ),
        await db[PASSWORD_RESETS].create_index(
            "expires_at", expireAfterSeconds=0, name="ttl_reset_expires_at"
        ),
        await db[PASSWORD_RESETS].create_index("user_id", name="ix_reset_user_id"),
    ]

    created[AUDIT_LOGS] = [
        await db[AUDIT_LOGS].create_index(
            [("user_id", 1), ("created_at", -1)], name="ix_audit_user_created"
        ),
        await db[AUDIT_LOGS].create_index("event", name="ix_audit_event"),
    ]

    created[RECEIPTS] = [
        await db[RECEIPTS].create_index(
            [("user_id", 1), ("created_at", -1)], name="ix_receipts_user_created"
        ),
        await db[RECEIPTS].create_index(
            [("user_id", 1), ("status", 1)], name="ix_receipts_user_status"
        ),
        await db[RECEIPTS].create_index(
            [("user_id", 1), ("purchased_at", -1)], name="ix_receipts_user_purchased"
        ),
        await db[RECEIPTS].create_index(
            [("user_id", 1), ("category", 1)], name="ix_receipts_user_category"
        ),
    ]

    created[IDEMPOTENCY_KEYS] = [
        await db[IDEMPOTENCY_KEYS].create_index(
            [("user_id", 1), ("key", 1)], unique=True, name="uq_idem_user_key"
        ),
        await db[IDEMPOTENCY_KEYS].create_index(
            "expires_at", expireAfterSeconds=0, name="ttl_idem_expires_at"
        ),
    ]

    created[JOBS] = [
        await db[JOBS].create_index(
            [("type", 1), ("status", 1), ("available_at", 1)],
            name="ix_jobs_type_status_available",
        ),
        await db[JOBS].create_index(
            [("status", 1), ("locked_until", 1)], name="ix_jobs_status_locked"
        ),
    ]

    return created
