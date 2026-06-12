"""BillingService rules — offline (stub verifiers, fake repos)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.core.errors import ConflictError, UnauthorizedError, ValidationError
from app.models.subscription import Subscription
from app.models.user import User
from app.services.billing_service import BillingService


class FakeUsers:
    def __init__(self) -> None:
        self.plans: dict[str, dict] = {}

    async def set_plan(self, user_id, *, plan, expires_at, source):
        self.plans[user_id] = {
            "plan": plan, "expires_at": expires_at, "source": source
        }


class FakeSubs:
    def __init__(self) -> None:
        self.rows: list[Subscription] = []

    async def create(self, sub):
        self.rows.append(sub)
        return sub

    async def get_by_store_id(self, platform, store_id):
        return next(
            (r for r in self.rows
             if r.platform == platform and r.store_subscription_id == store_id),
            None,
        )

    async def update_state(self, sub_id, *, status, expires_at, product_id=None):
        for r in self.rows:
            if r.id == sub_id:
                r.status = status
                r.expires_at = expires_at
                r.last_verified_at = datetime.now(UTC)
                if product_id:
                    r.product_id = product_id

    async def latest_for_user(self, user_id, platform=None):
        rows = [
            r for r in self.rows
            if r.user_id == user_id and (platform is None or r.platform == platform)
        ]
        return rows[-1] if rows else None


class StubGoogle:
    def __init__(self, info):
        self.info = info
        self.configured = True
        self.acknowledged: list[tuple[str, str]] = []
        self.calls = 0

    async def get_subscription(self, token):
        self.calls += 1
        return self.info

    async def acknowledge(self, product_id, token):
        self.acknowledged.append((product_id, token))


class StubApple:
    def __init__(self, payloads):
        self.payloads = payloads

    async def verify(self, jws):
        return self.payloads[jws]


def _settings(**kw) -> Settings:
    return Settings(app_env="local", **kw)


def _user() -> User:
    return User(email="x@y.com", password_hash="h")


FUTURE = datetime.now(UTC) + timedelta(days=30)


def test_google_verify_binds_acknowledges_and_projects_premium():
    users, subs = FakeUsers(), FakeSubs()
    google = StubGoogle(
        {"active": True, "expires_at": FUTURE, "product_id": "premium.monthly",
         "acknowledged": False}
    )
    svc = BillingService(users, subs, _settings(), google, StubApple({}))
    user = _user()
    out = asyncio.run(svc.verify_google(user, "tok-1", "premium.monthly"))
    assert out["active"] is True
    assert subs.rows[0].store_subscription_id == "tok-1"
    assert google.acknowledged == [("premium.monthly", "tok-1")]
    assert users.plans[user.id]["plan"] == "premium"
    assert users.plans[user.id]["source"] == "google"


def test_google_replay_to_another_account_conflicts():
    users, subs = FakeUsers(), FakeSubs()
    google = StubGoogle(
        {"active": True, "expires_at": FUTURE, "product_id": "p", "acknowledged": True}
    )
    svc = BillingService(users, subs, _settings(), google, StubApple({}))
    asyncio.run(svc.verify_google(_user(), "tok-1", "p"))
    with pytest.raises(ConflictError):
        asyncio.run(svc.verify_google(_user(), "tok-1", "p"))


def test_google_reverify_same_user_updates_not_duplicates():
    users, subs = FakeUsers(), FakeSubs()
    google = StubGoogle(
        {"active": True, "expires_at": FUTURE, "product_id": "p", "acknowledged": True}
    )
    svc = BillingService(users, subs, _settings(), google, StubApple({}))
    user = _user()
    asyncio.run(svc.verify_google(user, "tok-1", "p"))
    asyncio.run(svc.verify_google(user, "tok-1", "p"))
    assert len(subs.rows) == 1


def test_product_allow_list_rejects_unknown():
    svc = BillingService(
        FakeUsers(), FakeSubs(),
        _settings(billing_premium_products="premium.monthly,premium.yearly"),
        StubGoogle({"active": True, "expires_at": FUTURE, "product_id": "x",
                    "acknowledged": True}),
        StubApple({}),
    )
    with pytest.raises(ValidationError):
        asyncio.run(svc.verify_google(_user(), "tok", "weird.product"))


def test_apple_verify_checks_bundle_and_projects():
    users, subs = FakeUsers(), FakeSubs()
    ms = int(FUTURE.timestamp() * 1000)
    apple = StubApple({
        "good": {"bundleId": "com.expensemanager.rectrack",
                 "originalTransactionId": "ot-1", "productId": "premium.monthly",
                 "expiresDate": ms},
        "wrong": {"bundleId": "com.other.app", "originalTransactionId": "ot-2",
                  "productId": "p", "expiresDate": ms},
    })
    svc = BillingService(users, subs, _settings(), StubGoogle({}), apple)
    user = _user()
    out = asyncio.run(svc.verify_apple(user, "good"))
    assert out["active"] is True
    assert users.plans[user.id]["plan"] == "premium"
    with pytest.raises(UnauthorizedError):
        asyncio.run(svc.verify_apple(user, "wrong"))


def test_apple_notification_renewal_extends_known_subscription():
    users, subs = FakeUsers(), FakeSubs()
    ms_later = int((FUTURE + timedelta(days=30)).timestamp() * 1000)
    # Apple expiresDate is millisecond-precision; expect exactly that.
    later = datetime.fromtimestamp(ms_later / 1000, tz=UTC)
    apple = StubApple({
        "envelope": {"notificationType": "DID_RENEW",
                     "data": {"signedTransactionInfo": "txn"}},
        "txn": {"bundleId": "com.expensemanager.rectrack",
                "originalTransactionId": "ot-1", "productId": "premium.monthly",
                "expiresDate": ms_later},
    })
    svc = BillingService(users, subs, _settings(), StubGoogle({}), apple)
    asyncio.run(subs.create(Subscription(
        user_id="u-1", platform="apple", store_subscription_id="ot-1",
        product_id="premium.monthly", expires_at=FUTURE,
    )))
    asyncio.run(svc.handle_apple_notification("envelope"))
    assert subs.rows[0].expires_at == later
    assert users.plans["u-1"]["plan"] == "premium"


def test_apple_notification_for_unknown_subscription_is_ignored():
    users, subs = FakeUsers(), FakeSubs()
    apple = StubApple({
        "envelope": {"notificationType": "DID_RENEW",
                     "data": {"signedTransactionInfo": "txn"}},
        "txn": {"bundleId": "com.expensemanager.rectrack",
                "originalTransactionId": "ghost", "productId": "p",
                "expiresDate": int(FUTURE.timestamp() * 1000)},
    })
    svc = BillingService(users, subs, _settings(), StubGoogle({}), apple)
    asyncio.run(svc.handle_apple_notification("envelope"))
    assert subs.rows == [] and users.plans == {}


def test_reconcile_skips_when_not_near_expiry_and_runs_when_stale():
    users, subs = FakeUsers(), FakeSubs()
    google = StubGoogle(
        {"active": True, "expires_at": FUTURE, "product_id": "p",
         "acknowledged": True}
    )
    svc = BillingService(users, subs, _settings(), google, StubApple({}))

    far = User(email="a@b.c", password_hash="h", plan="premium",
               plan_source="google",
               plan_expires_at=datetime.now(UTC) + timedelta(days=30))
    asyncio.run(svc.reconcile_if_stale(far))
    assert google.calls == 0  # not near expiry

    near = User(email="a@b.c", password_hash="h", plan="premium",
                plan_source="google",
                plan_expires_at=datetime.now(UTC) + timedelta(hours=12))
    sub = Subscription(user_id=near.id, platform="google",
                       store_subscription_id="tok-9", product_id="p",
                       expires_at=near.plan_expires_at)
    sub.last_verified_at = datetime.now(UTC) - timedelta(days=1)
    asyncio.run(subs.create(sub))
    asyncio.run(svc.reconcile_if_stale(near))
    assert google.calls == 1
    assert users.plans[near.id]["expires_at"] == FUTURE


def test_unconfigured_google_is_a_clean_validation_error():
    google = StubGoogle({})
    google.configured = False
    svc = BillingService(FakeUsers(), FakeSubs(), _settings(), google, StubApple({}))
    with pytest.raises(ValidationError):
        asyncio.run(svc.verify_google(_user(), "tok", "p"))
