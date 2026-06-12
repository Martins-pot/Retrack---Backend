"""Federated sign-in: verify a Google/Apple ID token, resolve a local user.

Resolution order:
  1. (provider, sub) identity match → that user (emails may have changed; the
     subject is the durable key).
  2. Provider-VERIFIED email matching an existing local account → auto-link
     (the provider has asserted ownership of that mailbox — the standard rule).
     An UNverified provider email never links: that path raises and the user
     signs in with their password instead.
  3. Otherwise create a user, pre-verified (the provider verified the email,
     so the email-verification gate — and the email sender — are bypassed for
     this path entirely). A random password is set; "forgot password" later
     turns it into a real one.

The token decoder is injectable so the linking rules are unit-testable offline;
the default decoder verifies signature/aud/iss/exp against the provider JWKS
via PyJWT's cached PyJWKClient (requires the `cryptography` package).
"""

from __future__ import annotations

import secrets
from collections.abc import Callable

import jwt
from jwt import PyJWKClient

from app.core.config import Settings
from app.core.errors import UnauthorizedError, ValidationError
from app.core.security import hash_password
from app.models.auth_identity import AuthIdentity
from app.models.user import User
from app.repositories.auth_identity_repo import AuthIdentityRepository
from app.repositories.user_repo import UserRepository

_GOOGLE_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
_APPLE_JWKS = "https://appleid.apple.com/auth/keys"
_GOOGLE_ISS = {"accounts.google.com", "https://accounts.google.com"}
_APPLE_ISS = {"https://appleid.apple.com"}

_jwk_clients: dict[str, PyJWKClient] = {}


def _jwks(url: str) -> PyJWKClient:
    # PyJWKClient caches keys per kid; one client per URL per process.
    client = _jwk_clients.get(url)
    if client is None:
        client = PyJWKClient(url, cache_keys=True)
        _jwk_clients[url] = client
    return client


def default_decoder(provider: str, id_token: str, audiences: list[str]) -> dict:
    """Verify signature + aud + exp against the provider JWKS; check iss."""
    url = _GOOGLE_JWKS if provider == "google" else _APPLE_JWKS
    issuers = _GOOGLE_ISS if provider == "google" else _APPLE_ISS
    try:
        key = _jwks(url).get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256", "ES256"],
            audience=audiences,
            options={"require": ["exp", "iss", "sub", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid identity token.") from exc
    if claims.get("iss") not in issuers:
        raise UnauthorizedError("Invalid identity token issuer.")
    return claims


def _email_verified(provider: str, claims: dict) -> bool:
    v = claims.get("email_verified")
    if v is None:
        # Apple omits the claim on subsequent sign-ins; Apple emails (incl.
        # private-relay) are verified by construction.
        return provider == "apple" and bool(claims.get("email"))
    return v is True or str(v).lower() == "true"


class OAuthService:
    def __init__(
        self,
        users: UserRepository,
        identities: AuthIdentityRepository,
        settings: Settings,
        decoder: Callable[[str, str, list[str]], dict] | None = None,
    ) -> None:
        self._users = users
        self._identities = identities
        self._settings = settings
        self._decode = decoder or default_decoder

    def _audiences(self, provider: str) -> list[str]:
        raw = (
            self._settings.google_oauth_client_ids
            if provider == "google"
            else self._settings.apple_oauth_client_ids
        )
        return [a.strip() for a in raw.split(",") if a.strip()]

    async def authenticate(self, provider: str, id_token: str) -> User:
        if provider not in ("google", "apple"):
            raise ValidationError("Unknown sign-in provider.")
        audiences = self._audiences(provider)
        if not audiences:
            raise ValidationError(f"{provider} sign-in is not configured.")

        claims = self._decode(provider, id_token, audiences)
        subject = str(claims.get("sub") or "")
        if not subject:
            raise UnauthorizedError("Invalid identity token.")
        email = str(claims.get("email") or "").strip().lower()

        # 1. durable identity match
        ident = await self._identities.get(provider, subject)
        if ident is not None:
            user = await self._users.get_by_id(ident.user_id)
            if user is not None:
                return user
            # Dangling identity: the linked user was deleted. Remove the stale
            # row so the account can be re-created below instead of colliding
            # on uq_provider_subject (which surfaced as a 409 after deletion).
            await self._identities.delete(provider, subject)

        if not email:
            if provider != "apple":
                raise ValidationError(
                    "The provider did not share an email for this account."
                )
            # Apple shares the email only on the FIRST consent; the subject is
            # the durable key. Synthesize a stable address so a new account can
            # be created (sign-in IS sign-up). The (provider, subject) identity
            # row created below makes every later sign-in match at step 1,
            # email or not.
            email = f"apple-{subject}@appleid.users.rectrack"

        # 2. verified-email auto-link
        existing = await self._users.get_by_email(email)
        if existing is not None:
            if not _email_verified(provider, claims):
                raise UnauthorizedError(
                    "This email already has an account. Sign in with your password."
                )
            await self._identities.create(
                AuthIdentity(
                    user_id=existing.id,
                    provider=provider,
                    provider_subject=subject,
                    email_at_link=email,
                )
            )
            if not existing.email_verified:
                await self._users.set_email_verified(existing.id)
                existing.email_verified = True
            return existing

        # 3. new user — pre-verified, random password (reset flow sets a real one)
        user = User(
            email=email,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            email_verified=True,
        )
        created = await self._users.create(user)
        await self._identities.create(
            AuthIdentity(
                user_id=created.id,
                provider=provider,
                provider_subject=subject,
                email_at_link=email,
            )
        )
        return created
