"""OAuthService linking rules — offline (fake repos, stub decoder)."""

import asyncio

import pytest

from app.core.config import Settings
from app.core.errors import UnauthorizedError, ValidationError
from app.models.auth_identity import AuthIdentity
from app.models.user import User
from app.services.oauth_service import OAuthService


class FakeUsers:
    def __init__(self) -> None:
        self.by_id: dict[str, User] = {}

    async def create(self, user: User) -> User:
        self.by_id[user.id] = user
        return user

    async def get_by_id(self, user_id: str):
        return self.by_id.get(user_id)

    async def get_by_email(self, email: str):
        email = email.strip().lower()
        return next((u for u in self.by_id.values() if u.email == email), None)

    async def set_email_verified(self, user_id: str) -> None:
        self.by_id[user_id].email_verified = True


class FakeIdentities:
    def __init__(self) -> None:
        self.rows: list[AuthIdentity] = []

    async def create(self, ident: AuthIdentity) -> AuthIdentity:
        self.rows.append(ident)
        return ident

    async def get(self, provider: str, subject: str):
        return next(
            (r for r in self.rows
             if r.provider == provider and r.provider_subject == subject),
            None,
        )


def _settings() -> Settings:
    return Settings(
        app_env="local",
        google_oauth_client_ids="web-id,android-id",
        apple_oauth_client_ids="com.expensemanager.rectrack",
    )


def _service(users, identities, claims_by_token):
    def decoder(provider, token, audiences):
        return claims_by_token[token]
    return OAuthService(users, identities, _settings(), decoder=decoder)


def test_new_google_user_is_created_pre_verified():
    users, idents = FakeUsers(), FakeIdentities()
    svc = _service(users, idents, {
        "t1": {"sub": "g-1", "email": "Liko@Gmail.com", "email_verified": True}
    })
    user = asyncio.run(svc.authenticate("google", "t1"))
    assert user.email == "liko@gmail.com"
    assert user.email_verified is True
    assert idents.rows[0].provider_subject == "g-1"


def test_identity_match_wins_even_if_email_changed():
    users, idents = FakeUsers(), FakeIdentities()
    svc = _service(users, idents, {
        "t1": {"sub": "g-1", "email": "old@x.com", "email_verified": True},
        "t2": {"sub": "g-1", "email": "new@x.com", "email_verified": True},
    })
    first = asyncio.run(svc.authenticate("google", "t1"))
    second = asyncio.run(svc.authenticate("google", "t2"))
    assert second.id == first.id
    assert len(idents.rows) == 1


def test_verified_email_auto_links_existing_account_and_backfills_verification():
    users, idents = FakeUsers(), FakeIdentities()
    existing = User(email="liko@gmail.com", password_hash="h", email_verified=False)
    asyncio.run(users.create(existing))
    svc = _service(users, idents, {
        "t1": {"sub": "g-9", "email": "liko@gmail.com", "email_verified": True}
    })
    user = asyncio.run(svc.authenticate("google", "t1"))
    assert user.id == existing.id
    assert users.by_id[existing.id].email_verified is True
    assert idents.rows[0].user_id == existing.id


def test_unverified_provider_email_never_links():
    users, idents = FakeUsers(), FakeIdentities()
    asyncio.run(users.create(User(email="liko@gmail.com", password_hash="h")))
    svc = _service(users, idents, {
        "t1": {"sub": "g-9", "email": "liko@gmail.com", "email_verified": False}
    })
    with pytest.raises(UnauthorizedError):
        asyncio.run(svc.authenticate("google", "t1"))
    assert idents.rows == []


def test_apple_missing_email_verified_claim_counts_as_verified():
    users, idents = FakeUsers(), FakeIdentities()
    svc = _service(users, idents, {
        "t1": {"sub": "a-1", "email": "relay@privaterelay.appleid.com"}
    })
    user = asyncio.run(svc.authenticate("apple", "t1"))
    assert user.email_verified is True


def test_unconfigured_provider_is_a_validation_error():
    users, idents = FakeUsers(), FakeIdentities()
    svc = OAuthService(users, idents, Settings(app_env="local"), decoder=lambda *a: {})
    with pytest.raises(ValidationError):
        asyncio.run(svc.authenticate("google", "t1"))


def test_missing_subject_is_unauthorized():
    users, idents = FakeUsers(), FakeIdentities()
    svc = _service(users, idents, {"t1": {"email": "x@y.com", "email_verified": True}})
    with pytest.raises(UnauthorizedError):
        asyncio.run(svc.authenticate("google", "t1"))
