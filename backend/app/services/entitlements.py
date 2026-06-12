"""Plans and entitlements — the single authority on "what can this user do".

Every limit check in the codebase goes through this service; limits live in
Settings so they are tunable per environment without a release. In soak mode
(``entitlements_enforced = False``, the default) every user resolves to
premium, so the enforcement code paths run in production without blocking
anyone — the launch switch is one env var.

The receipt counter is injectable so the quota rules are unit-testable
offline; the default counts this month's non-deleted receipts by
``created_at`` (a quota on SCANS performed, deliberately not on
``purchased_at`` — backfilling old receipts shouldn't eat the month's quota
twice over, and the reset boundary must match the billing month).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.models.user import User

FREE = "free"
PREMIUM = "premium"


def _month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(UTC)
    start = datetime(now.year, now.month, 1, tzinfo=UTC)
    if now.month == 12:
        nxt = datetime(now.year + 1, 1, 1, tzinfo=UTC)
    else:
        nxt = datetime(now.year, now.month + 1, 1, tzinfo=UTC)
    return start, nxt


def default_receipt_counter(
    db: AsyncIOMotorDatabase,
) -> Callable[[str], Awaitable[int]]:
    async def count(user_id: str) -> int:
        start, _ = _month_bounds()
        return await db["receipts"].count_documents(
            {
                "user_id": user_id,
                "deleted": {"$ne": True},
                "deleted_at": None,
                "created_at": {"$gte": start},
            }
        )

    return count


class EntitlementsService:
    def __init__(
        self,
        settings: Settings,
        count_receipts_this_month: Callable[[str], Awaitable[int]],
    ) -> None:
        self._settings = settings
        self._count = count_receipts_this_month

    # ---- plan resolution ----

    def effective_plan(self, user: User, now: datetime | None = None) -> str:
        if not self._settings.entitlements_enforced:
            return PREMIUM  # soak mode
        if user.plan == PREMIUM:
            exp = user.plan_expires_at
            if exp is None or exp > (now or datetime.now(UTC)):
                return PREMIUM
        return FREE

    def limits_for(self, plan: str) -> dict:
        if plan == PREMIUM:
            return {
                "receipts_per_month": None,
                "history_days": None,
                "budget_slots": None,
                "insights_top": None,
                "trend_granularities": ["day", "week", "month", "year"],
                "export": True,
                "recurring": True,
                "duplicates": True,
            }
        return {
            "receipts_per_month": self._settings.free_receipts_per_month,
            "history_days": self._settings.free_history_days,
            "budget_slots": self._settings.free_budget_slots,
            "insights_top": 3,
            "trend_granularities": ["month"],
            "export": False,
            "recurring": False,
            "duplicates": False,
        }

    # ---- usage + checks ----

    async def usage(self, user_id: str) -> dict:
        used = await self._count(user_id)
        _, resets_at = _month_bounds()
        return {"receipts_this_month": used, "resets_at": resets_at.isoformat()}

    async def check_receipt_quota(self, user: User) -> None:
        """Raise when a FREE user is at their monthly scan cap (enforced mode)."""
        plan = self.effective_plan(user)
        limit = self.limits_for(plan)["receipts_per_month"]
        if limit is None:
            return
        used = await self._count(user.id)
        if used >= limit:
            raise ForbiddenError(
                f"Monthly scan limit reached ({used}/{limit}). "
                "Upgrade to Premium for unlimited scans."
            )

    async def me_payload(self, user: User) -> dict:
        plan = self.effective_plan(user)
        return {
            "plan": user.plan,
            "effective_plan": plan,
            "enforced": self._settings.entitlements_enforced,
            "expires_at": (
                user.plan_expires_at.isoformat() if user.plan_expires_at else None
            ),
            "source": user.plan_source,
            "limits": self.limits_for(plan),
            "usage": await self.usage(user.id),
        }
