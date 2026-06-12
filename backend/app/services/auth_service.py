"""Authentication service — registration, verification, login, refresh, logout,
password reset, and the audit trail.

Owns the workflow; routers stay thin and repositories stay Mongo-only.

Refresh-token rotation with reuse detection (Day 5)
---------------------------------------------------
Each login starts a token *family*. On refresh the presented token is rotated:
the old token is marked used and a new token is issued in the same family. If a
token that was already used is presented again, that is treated as theft — the
entire family is revoked and the user's ``token_version`` is bumped (which
invalidates every outstanding access token), forcing a fresh login everywhere.
Logout deletes the presented refresh token (single-session sign-out).

Password reset (Day 6)
----------------------
``request_password_reset`` is privacy-preserving: it always succeeds the same
way whether or not the email exists, and only mints a token for a verified
account. ``reset_password`` consumes a single-use token, sets the new password,
then revokes everything — access tokens (via ``token_version``), all refresh
sessions, and any other outstanding reset tokens.

Audit trail (Day 6)
-------------------
Security-relevant events are appended to the audit log when an audit repository
is wired in. It is optional so the service can be constructed without it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.errors import (
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    make_email_token,
    read_email_token,
    verify_password,
)
from app.models.password_reset import PasswordResetToken
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.notifications.email import EmailSender
from app.repositories.audit_log_repo import AuditLogRepository
from app.repositories.password_reset_repo import PasswordResetRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.user_repo import UserRepository


@dataclass(frozen=True)
class AuditContext:
    """Request-derived metadata for audit entries (never persisted on its own)."""

    ip: str | None = None
    user_agent: str | None = None


@dataclass
class LoginResult:
    access_token: str
    refresh_token: str
    expires_in: int
    user: User


class AuthService:
    def __init__(
        self,
        users: UserRepository,
        refresh_tokens: RefreshTokenRepository,
        email: EmailSender,
        settings: Settings,
        password_resets: PasswordResetRepository | None = None,
        audit: AuditLogRepository | None = None,
    ) -> None:
        self._users = users
        self._refresh = refresh_tokens
        self._email = email
        self._settings = settings
        self._password_resets = password_resets
        self._audit_repo = audit

    async def register(
        self, email: str, password: str, ctx: AuditContext | None = None
    ) -> User:
        user = User(email=email, password_hash=hash_password(password))
        created = await self._users.create(user)  # ConflictError on duplicate email
        await self._send_verification(created)
        await self._audit("auth.user_registered", user_id=created.id, ctx=ctx)
        return created

    async def verify_email(
        self, token: str, ctx: AuditContext | None = None
    ) -> None:
        user_id = read_email_token(token, self._settings)
        if user_id is None:
            raise ValidationError("Invalid or expired verification link.")
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        if user.email_verified:
            return  # idempotent
        await self._users.set_email_verified(user_id)
        await self._audit("auth.email_verified", user_id=user_id, ctx=ctx)

    async def login(
        self, email: str, password: str, ctx: AuditContext | None = None
    ) -> LoginResult:
        user = await self._users.get_by_email(email)
        if user is None:
            # Equalize timing so a missing account is indistinguishable.
            verify_password(DUMMY_PASSWORD_HASH, password)
            await self._audit("auth.login_failed", ctx=ctx, reason="no_user")
            raise UnauthorizedError("Invalid email or password.")
        if not verify_password(user.password_hash, password):
            await self._audit(
                "auth.login_failed", user_id=user.id, ctx=ctx, reason="bad_password"
            )
            raise UnauthorizedError("Invalid email or password.")
        if not user.email_verified:
            await self._audit(
                "auth.login_failed", user_id=user.id, ctx=ctx, reason="unverified"
            )
            raise ForbiddenError("Please verify your email before logging in.")

        result = await self._issue_tokens(user)
        await self._audit("auth.login_succeeded", user_id=user.id, ctx=ctx)
        return result

    async def refresh(
        self, raw_refresh_token: str, ctx: AuditContext | None = None
    ) -> LoginResult:
        token = await self._refresh.get_by_hash(hash_token(raw_refresh_token))
        if token is None:
            raise UnauthorizedError("Invalid refresh token.")
        if token.expires_at <= datetime.now(UTC):
            raise UnauthorizedError("Refresh token has expired.")
        if token.used:
            # A rotated token presented a second time means the chain leaked.
            # Burn the whole family and revoke all access tokens for the user.
            await self._refresh.revoke_family(token.family_id)
            await self._users.bump_token_version(token.user_id)
            await self._audit(
                "auth.refresh_reuse_detected", user_id=token.user_id, ctx=ctx
            )
            raise UnauthorizedError(
                "Refresh token reuse detected. Please log in again."
            )

        await self._refresh.mark_used(token.id)
        user = await self._users.get_by_id(token.user_id)
        if user is None:
            raise UnauthorizedError("User not found.")
        result = await self._issue_tokens(user, family_id=token.family_id)
        await self._audit("auth.token_refreshed", user_id=user.id, ctx=ctx)
        return result

    async def logout(
        self, raw_refresh_token: str, ctx: AuditContext | None = None
    ) -> None:
        # Single-session sign-out. Idempotent: an unknown token is a no-op.
        token_hash = hash_token(raw_refresh_token)
        token = await self._refresh.get_by_hash(token_hash)
        await self._refresh.delete_by_hash(token_hash)
        await self._audit(
            "auth.logout", user_id=token.user_id if token else None, ctx=ctx
        )

    async def request_password_reset(
        self, email: str, ctx: AuditContext | None = None
    ) -> None:
        # Always behaves identically so the response never reveals whether an
        # account exists. A token is minted only for a verified account.
        user = await self._users.get_by_email(email)
        if user is not None and user.email_verified and self._password_resets is not None:
            raw = generate_refresh_token()
            await self._password_resets.create(
                PasswordResetToken(
                    user_id=user.id,
                    token_hash=hash_token(raw),
                    expires_at=datetime.now(UTC)
                    + timedelta(seconds=self._settings.password_reset_ttl_seconds),
                )
            )
            await self._send_password_reset(user, raw)
            await self._audit("password.reset_requested", user_id=user.id, ctx=ctx)

    async def reset_password(
        self, token: str, new_password: str, ctx: AuditContext | None = None
    ) -> None:
        rec = (
            await self._password_resets.get_by_hash(hash_token(token))
            if self._password_resets is not None
            else None
        )
        if rec is None or rec.used or rec.expires_at <= datetime.now(UTC):
            raise ValidationError("Invalid or expired password reset link.")
        user = await self._users.get_by_id(rec.user_id)
        if user is None:
            raise ValidationError("Invalid or expired password reset link.")

        await self._users.set_password(user.id, hash_password(new_password))
        await self._password_resets.mark_used(rec.id)
        # Revoke everything: access tokens, all refresh sessions, stray resets.
        await self._users.bump_token_version(user.id)
        await self._refresh.delete_for_user(user.id)
        await self._password_resets.delete_for_user(user.id)
        await self._audit("password.reset_completed", user_id=user.id, ctx=ctx)

    async def login_oauth(
        self, user: User, provider: str, ctx: AuditContext | None = None
    ) -> LoginResult:
        """Mint the standard token pair for an OAuth-verified user.

        Same rotation/family machinery as password login; the email-verified
        gate does not apply (the provider verified the email).
        """
        result = await self._issue_tokens(user)
        await self._audit(
            "auth.oauth_login_succeeded", user_id=user.id, ctx=ctx, provider=provider
        )
        return result

    async def _issue_tokens(
        self, user: User, family_id: str | None = None
    ) -> LoginResult:
        access = create_access_token(
            user_id=user.id,
            email_verified=user.email_verified,
            token_version=user.token_version,
            settings=self._settings,
        )
        raw_refresh = generate_refresh_token()
        new_token = RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=datetime.now(UTC)
            + timedelta(seconds=self._settings.refresh_token_ttl_seconds),
        )
        if family_id is not None:
            new_token.family_id = family_id  # continue the rotated chain
        await self._refresh.create(new_token)
        return LoginResult(
            access_token=access,
            refresh_token=raw_refresh,
            expires_in=self._settings.access_token_ttl_seconds,
            user=user,
        )

    async def _audit(
        self,
        event: str,
        *,
        user_id: str | None = None,
        ctx: AuditContext | None = None,
        **metadata: object,
    ) -> None:
        if self._audit_repo is None:
            return
        await self._audit_repo.record(
            event=event,
            user_id=user_id,
            ip=ctx.ip if ctx else None,
            user_agent=ctx.user_agent if ctx else None,
            metadata=dict(metadata) or None,
        )

    async def _send_verification(self, user: User) -> None:
        token = make_email_token(user.id, self._settings)
        url = (
            f"{self._settings.public_base_url}{self._settings.api_v1_prefix}"
            f"/auth/verify?token={token}"
        )
        await self._email.send(
            to=user.email,
            subject="Verify your email",
            html=f'<p>Welcome to Receipt Scanner.</p><p><a href="{url}">Verify your email</a></p>',
            text=f"Welcome to Receipt Scanner. Verify your email: {url}",
        )

    async def _send_password_reset(self, user: User, raw_token: str) -> None:
        # The app's Reset screen takes a pasted code; there is no web reset
        # page, so the email leads with the code itself.
        await self._email.send(
            to=user.email,
            subject="Reset your password",
            html=(
                "<p>We received a request to reset your password.</p>"
                "<p>Enter this code in the app:</p>"
                f'<p style="font-size:18px"><strong><code>{raw_token}</code></strong></p>'
                "<p>The code expires in 1 hour. If you did not request this, "
                "you can ignore this email.</p>"
            ),
            text=(
                "We received a request to reset your password.\n"
                f"Enter this code in the app: {raw_token}\n"
                "The code expires in 1 hour. If you did not request this, "
                "you can ignore this email."
            ),
        )
