"""Email delivery.

Two backends behind one interface: a console/log sender for local + tests
(no credentials needed) and a Brevo HTTP-API sender for real environments.
The HTTP API is used (not SMTP) because it works on PaaS hosts that block
outbound SMTP ports.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import httpx

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("app.email")


class EmailSender(ABC):
    @abstractmethod
    async def send(
        self, *, to: str, subject: str, html: str, text: str | None = None
    ) -> None: ...


class ConsoleEmailSender(EmailSender):
    async def send(self, *, to: str, subject: str, html: str, text: str | None = None) -> None:
        log.info(
            "email_console",
            extra={"to": to, "subject": subject, "body": text or html},
        )


class BrevoEmailSender(EmailSender):
    _ENDPOINT = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, api_key: str, sender_email: str, sender_name: str) -> None:
        self._api_key = api_key
        self._sender = {"email": sender_email, "name": sender_name}

    async def send(self, *, to: str, subject: str, html: str, text: str | None = None) -> None:
        payload: dict = {
            "sender": self._sender,
            "to": [{"email": to}],
            "subject": subject,
            "htmlContent": html,
        }
        if text:
            payload["textContent"] = text
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                self._ENDPOINT,
                json=payload,
                headers={"api-key": self._api_key, "content-type": "application/json"},
            )
            resp.raise_for_status()


def build_email_sender(settings: Settings) -> EmailSender:
    if settings.email_backend == "brevo":
        if not settings.brevo_api_key:
            raise RuntimeError("EMAIL_BACKEND=brevo requires BREVO_API_KEY to be set.")
        return BrevoEmailSender(
            settings.brevo_api_key, settings.email_from, settings.email_from_name
        )
    return ConsoleEmailSender()
