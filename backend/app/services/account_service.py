"""Account operations: full data export and irreversible account deletion."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.schemas.account import AccountExportResponse, UserProfile
from app.schemas.receipts import ReceiptPublic

log = get_logger("app.account")


class AccountService:
    def __init__(self, users, receipts, account_repo, uploads) -> None:
        self._users = users
        self._receipts = receipts
        self._account = account_repo
        self._uploads = uploads

    async def export(self, user_id: str) -> AccountExportResponse:
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        rows = await self._receipts.list(user_id, limit=10000)
        return AccountExportResponse(
            exported_at=datetime.now(UTC),
            user=UserProfile.model_validate(user, from_attributes=True),
            receipts=[
                ReceiptPublic.model_validate(r, from_attributes=True) for r in rows
            ],
        )

    async def delete(self, user_id: str) -> dict[str, int]:
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        keys = await self._account.collect_object_keys(user_id)
        counts = await self._account.purge_user(user_id)
        for key in keys:
            await self._uploads.delete(key)  # purge stored images (idempotent)
        log.info("account_deleted", extra={"user_id": user_id, "objects": len(keys)})
        return counts
