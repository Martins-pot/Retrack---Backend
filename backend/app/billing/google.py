"""Google Play subscription verification (androidpublisher v3).

No Google SDK: a service-account JWT (RS256 — `cryptography` landed Day 25) is
exchanged for an access token, then subscriptionsv2 is queried over httpx.
Acknowledge is exposed so the service can confirm server-side — Google
auto-refunds purchases left unacknowledged for 3 days.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime

import httpx
import jwt

from app.core.config import Settings
from app.core.errors import UnauthorizedError, ValidationError

_TOKEN_URL = "https://oauth2.googleapis.com/token"
_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
_API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"

_ACTIVE_STATES = {
    "SUBSCRIPTION_STATE_ACTIVE",
    "SUBSCRIPTION_STATE_IN_GRACE_PERIOD",
}


class GooglePlayVerifier:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._access_token: str | None = None
        self._token_exp: float = 0.0
        self._sa: dict | None = None

    @property
    def configured(self) -> bool:
        return bool(self._settings.google_play_sa_json)


    def _load_sa(self) -> dict:
        try:
            with open(self._settings.google_play_sa_json) as fh:
                return json.load(fh)
        except OSError as exc:
            raise ValidationError(
                "Google Play verification is not configured."
            ) from exc

    async def _token(self) -> str:
        if self._access_token and time.time() < self._token_exp - 60:
            return self._access_token
        if self._sa is None:
            # File read off the event loop; parsed once per process.
            self._sa = await asyncio.to_thread(self._load_sa)
        sa = self._sa
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": sa["client_email"],
                "scope": _SCOPE,
                "aud": _TOKEN_URL,
                "iat": now,
                "exp": now + 3600,
            },
            sa["private_key"],
            algorithm="RS256",
        )
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                _TOKEN_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        self._access_token = data["access_token"]
        self._token_exp = now + int(data.get("expires_in", 3600))
        return self._access_token

    async def get_subscription(self, purchase_token: str) -> dict:
        """Return {active, expires_at, product_id, acknowledged} or raise."""
        pkg = self._settings.google_play_package_name
        token = await self._token()
        url = f"{_API}/{pkg}/purchases/subscriptionsv2/tokens/{purchase_token}"
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code in (400, 404, 410):
            raise UnauthorizedError("Purchase could not be verified with Google Play.")
        resp.raise_for_status()
        body = resp.json()

        line_items = body.get("lineItems") or []
        expiry: datetime | None = None
        product_id = ""
        for item in line_items:
            raw = item.get("expiryTime")
            if raw:
                ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
                if expiry is None or ts > expiry:
                    expiry = ts
                    product_id = item.get("productId", "")
        return {
            "active": body.get("subscriptionState") in _ACTIVE_STATES,
            "expires_at": expiry,
            "product_id": product_id,
            "acknowledged": body.get("acknowledgementState")
            == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED",
        }

    async def acknowledge(self, product_id: str, purchase_token: str) -> None:
        pkg = self._settings.google_play_package_name
        token = await self._token()
        url = (
            f"{_API}/{pkg}/purchases/subscriptions/{product_id}"
            f"/tokens/{purchase_token}:acknowledge"
        )
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                url, json={}, headers={"Authorization": f"Bearer {token}"}
            )
            # 409/400 "already acknowledged" is success for our purposes.
            if resp.status_code not in (200, 204, 400, 409):
                resp.raise_for_status()
