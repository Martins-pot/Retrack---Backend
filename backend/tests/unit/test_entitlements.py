"""Entitlement rules — offline (injected counter, no Mongo)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.models.user import User
from app.services.entitlements import FREE, PREMIUM, EntitlementsService


def _svc(count: int, enforced: bool = True, per_month: int = 25) -> EntitlementsService:
    async def counter(_user_id: str) -> int:
        return count

    return EntitlementsService(
        Settings(
            app_env="local",
            entitlements_enforced=enforced,
            free_receipts_per_month=per_month,
        ),
        counter,
    )


def _user(**kw) -> User:
    return User(email="x@y.com", password_hash="h", **kw)


def test_soak_mode_everyone_is_premium_and_quota_never_fires():
    svc = _svc(count=10_000, enforced=False)
    user = _user()  # plan defaults to free
    assert svc.effective_plan(user) == PREMIUM
    asyncio.run(svc.check_receipt_quota(user))  # no raise


def test_free_user_under_limit_passes_at_24_of_25():
    svc = _svc(count=24)
    asyncio.run(svc.check_receipt_quota(_user()))  # no raise


def test_free_user_blocked_at_25_of_25():
    svc = _svc(count=25)
    with pytest.raises(ForbiddenError) as exc:
        asyncio.run(svc.check_receipt_quota(_user()))
    assert "25/25" in str(exc.value)


def test_premium_user_is_never_capped():
    svc = _svc(count=10_000)
    asyncio.run(svc.check_receipt_quota(_user(plan="premium")))  # no raise


def test_expired_premium_resolves_to_free():
    svc = _svc(count=0)
    past = datetime.now(UTC) - timedelta(days=1)
    assert svc.effective_plan(_user(plan="premium", plan_expires_at=past)) == FREE


def test_unexpired_premium_resolves_to_premium():
    svc = _svc(count=0)
    future = datetime.now(UTC) + timedelta(days=30)
    assert svc.effective_plan(_user(plan="premium", plan_expires_at=future)) == PREMIUM


def test_me_payload_shape_and_usage():
    svc = _svc(count=7)
    payload = asyncio.run(svc.me_payload(_user()))
    assert payload["effective_plan"] == FREE
    assert payload["enforced"] is True
    assert payload["limits"]["receipts_per_month"] == 25
    assert payload["usage"]["receipts_this_month"] == 7
    assert payload["usage"]["resets_at"].startswith("20")


def test_limits_tunable_via_settings():
    svc = _svc(count=29, per_month=30)
    asyncio.run(svc.check_receipt_quota(_user()))  # 29/30 passes
