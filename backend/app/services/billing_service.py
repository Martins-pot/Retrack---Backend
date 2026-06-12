"""Billing workflow — store proof in, plan projection out.

The server is the entitlement truth: clients send proof (a Play purchase
token / a StoreKit 2 signed transaction), the store confirms it, and only then
does ``users.plan`` change. Rules:

- Cross-account replay guard: a store subscription id binds to ONE user,
  forever (unique index backstop). Presenting another account's token → 409.
- Acknowledge-after-confirm (Google): acknowledged server-side only after a
  successful verify — unacknowledged purchases auto-refund after 3 days.
- Downgrades are passive: an expiry in the past makes ``effective_plan``
  resolve to free (Day 26); renewals extend ``plan_expires_at``.
- Reconciliation is lazy: a Google-sourced premium near/past expiry and not
  recently verified is re-checked when /plans/me is consulted. Apple stays
  push-style via Server Notifications V2.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.errors import ConflictError, UnauthorizedError, ValidationError
from app.core.logging import get_logger
from app.models.subscription import Subscription
from app.models.user import User

log = get_logger("app.billing")


class BillingService:
    def __init__(
        self,
        users,
        subscriptions,
        settings: Settings,
        google_verifier,
        apple_verifier,
    ) -> None:
        self._users = users
        self._subs = subscriptions
        self._settings = settings
        self._google = google_verifier
        self._apple = apple_verifier

    # ---- shared ----

    def _check_product(self, product_id: str) -> None:
        allowed = [
            p.strip()
            for p in self._settings.billing_premium_products.split(",")
            if p.strip()
        ]
        if allowed and product_id not in allowed:
            raise ValidationError("Unknown subscription product.")

    async def _bind_subscription(
        self,
        *,
        user_id: str,
        platform: str,
        store_id: str,
        product_id: str,
        active: bool,
        expires_at: datetime | None,
    ) -> Subscription:
        existing = await self._subs.get_by_store_id(platform, store_id)
        if existing is not None:
            if existing.user_id != user_id:
                raise ConflictError(
                    "This subscription is already linked to another account."
                )
            await self._subs.update_state(
                existing.id,
                status="active" if active else "expired",
                expires_at=expires_at,
                product_id=product_id or None,
            )
            return existing
        return await self._subs.create(
            Subscription(
                user_id=user_id,
                platform=platform,
                store_subscription_id=store_id,
                product_id=product_id,
                status="active" if active else "expired",
                expires_at=expires_at,
            )
        )

    async def _project_plan(
        self, user_id: str, *, active: bool, expires_at: datetime | None, source: str
    ) -> None:
        if active and expires_at is not None:
            await self._users.set_plan(
                user_id, plan="premium", expires_at=expires_at, source=source
            )
        else:
            # Passive downgrade: keep the record; expiry does the gating.
            await self._users.set_plan(
                user_id, plan="premium" if expires_at else "free",
                expires_at=expires_at, source=source,
            )

    # ---- Google ----

    async def verify_google(
        self, user: User, purchase_token: str, product_id: str
    ) -> dict:
        if not self._google.configured:
            raise ValidationError("Google Play verification is not configured.")
        self._check_product(product_id)
        info = await self._google.get_subscription(purchase_token)
        await self._bind_subscription(
            user_id=user.id,
            platform="google",
            store_id=purchase_token,
            product_id=info["product_id"] or product_id,
            active=info["active"],
            expires_at=info["expires_at"],
        )
        if info["active"] and not info["acknowledged"]:
            await self._google.acknowledge(
                info["product_id"] or product_id, purchase_token
            )
        await self._project_plan(
            user.id,
            active=info["active"],
            expires_at=info["expires_at"],
            source="google",
        )
        log.info(
            "billing_google_verified",
            extra={"user_id": user.id, "active": info["active"]},
        )
        return {
            "platform": "google",
            "active": info["active"],
            "expires_at": info["expires_at"].isoformat() if info["expires_at"] else None,
        }

    # ---- Apple ----

    @staticmethod
    def _apple_expiry(payload: dict) -> datetime | None:
        ms = payload.get("expiresDate")
        if ms is None:
            return None
        return datetime.fromtimestamp(int(ms) / 1000, tz=UTC)

    async def verify_apple(self, user: User, signed_transaction: str) -> dict:
        payload = await self._apple.verify(signed_transaction)
        if payload.get("bundleId") != self._settings.apple_bundle_id:
            raise UnauthorizedError("Transaction is for a different app.")
        product_id = payload.get("productId", "")
        self._check_product(product_id)
        store_id = str(payload.get("originalTransactionId") or "")
        if not store_id:
            raise UnauthorizedError("Transaction is missing its identifier.")
        expires_at = self._apple_expiry(payload)
        revoked = payload.get("revocationDate") is not None
        active = (
            not revoked
            and expires_at is not None
            and expires_at > datetime.now(UTC)
        )
        await self._bind_subscription(
            user_id=user.id,
            platform="apple",
            store_id=store_id,
            product_id=product_id,
            active=active,
            expires_at=expires_at,
        )
        await self._project_plan(
            user.id, active=active, expires_at=expires_at, source="apple"
        )
        log.info(
            "billing_apple_verified", extra={"user_id": user.id, "active": active}
        )
        return {
            "platform": "apple",
            "active": active,
            "expires_at": expires_at.isoformat() if expires_at else None,
        }

    async def handle_apple_notification(self, signed_payload: str) -> None:
        """App Store Server Notifications V2 — keep state fresh push-style."""
        envelope = await self._apple.verify(signed_payload)
        data = envelope.get("data") or {}
        signed_txn = data.get("signedTransactionInfo")
        if not signed_txn:
            log.info(
                "billing_apple_notification_ignored",
                extra={"type": envelope.get("notificationType")},
            )
            return
        txn = await self._apple.verify(signed_txn)
        if txn.get("bundleId") != self._settings.apple_bundle_id:
            return
        store_id = str(txn.get("originalTransactionId") or "")
        sub = await self._subs.get_by_store_id("apple", store_id)
        if sub is None:
            # Purchase we never saw a verify for (e.g. family sharing edge) —
            # nothing to bind it to; the client's next verify will.
            log.info("billing_apple_notification_unmatched", extra={"id": store_id})
            return
        expires_at = self._apple_expiry(txn)
        revoked = txn.get("revocationDate") is not None
        active = (
            not revoked
            and expires_at is not None
            and expires_at > datetime.now(UTC)
        )
        await self._subs.update_state(
            sub.id,
            status="revoked" if revoked else ("active" if active else "expired"),
            expires_at=expires_at,
            product_id=txn.get("productId"),
        )
        await self._project_plan(
            sub.user_id, active=active, expires_at=expires_at, source="apple"
        )
        log.info(
            "billing_apple_notification_applied",
            extra={
                "type": envelope.get("notificationType"),
                "user_id": sub.user_id,
                "active": active,
            },
        )

    # ---- lazy reconciliation (ridden by /plans/me) ----

    async def reconcile_if_stale(self, user: User) -> None:
        """Re-verify a Google-sourced premium near/past expiry, at most ~6-hourly."""
        if user.plan != "premium" or user.plan_source != "google":
            return
        if not self._google.configured or user.plan_expires_at is None:
            return
        now = datetime.now(UTC)
        window = timedelta(days=self._settings.billing_reconcile_window_days)
        if user.plan_expires_at - now > window:
            return  # not near expiry yet
        sub = await self._subs.latest_for_user(user.id, platform="google")
        if sub is None:
            return
        stale_floor = timedelta(seconds=self._settings.billing_reconcile_stale_seconds)
        if now - sub.last_verified_at < stale_floor:
            return  # checked recently
        info = await self._google.get_subscription(sub.store_subscription_id)
        await self._subs.update_state(
            sub.id,
            status="active" if info["active"] else "expired",
            expires_at=info["expires_at"],
            product_id=info["product_id"] or None,
        )
        await self._project_plan(
            user.id,
            active=info["active"],
            expires_at=info["expires_at"],
            source="google",
        )
        log.info(
            "billing_google_reconciled",
            extra={"user_id": user.id, "active": info["active"]},
        )
