"""Dependency providers.

Thin factories wiring repositories, adapters, and services to live config and
a Mongo handle. Used as FastAPI ``Depends``; overridden directly in tests.
"""

from __future__ import annotations

from app.billing.apple import AppleJwsVerifier
from app.billing.google import GooglePlayVerifier
from app.core import db
from app.core.config import get_settings
from app.notifications.email import EmailSender, build_email_sender
from app.ocr.base import OcrProvider
from app.ocr.google_vision import build_ocr_provider
from app.queue.base import JobQueue
from app.queue.mongo_queue import MongoJobQueue
from app.repositories.account_repo import AccountRepository
from app.repositories.analytics_repo import AnalyticsRepository
from app.repositories.audit_log_repo import AuditLogRepository
from app.repositories.auth_identity_repo import AuthIdentityRepository
from app.repositories.event_repo import EventRepository
from app.repositories.idempotency_repo import IdempotencyRepository
from app.repositories.password_reset_repo import PasswordResetRepository
from app.repositories.receipt_repo import ReceiptRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.subscription_repo import SubscriptionRepository
from app.repositories.user_repo import UserRepository
from app.services.account_service import AccountService
from app.services.auth_service import AuthService
from app.services.billing_service import BillingService
from app.services.engagement import EngagementService
from app.services.entitlements import (
    EntitlementsService,
    default_receipt_counter,
)
from app.services.oauth_service import OAuthService
from app.services.receipt_service import ReceiptService
from app.services.upload_service import UploadService
from app.storage import s3_storage


def get_user_repo() -> UserRepository:
    return UserRepository(db.get_db())


def get_refresh_token_repo() -> RefreshTokenRepository:
    return RefreshTokenRepository(db.get_db())


def get_password_reset_repo() -> PasswordResetRepository:
    return PasswordResetRepository(db.get_db())


def get_audit_log_repo() -> AuditLogRepository:
    return AuditLogRepository(db.get_db())


def get_email_sender() -> EmailSender:
    return build_email_sender(get_settings())


def get_auth_service() -> AuthService:
    return AuthService(
        get_user_repo(),
        get_refresh_token_repo(),
        get_email_sender(),
        get_settings(),
        password_resets=get_password_reset_repo(),
        audit=get_audit_log_repo(),
    )


def get_auth_identity_repo() -> AuthIdentityRepository:
    return AuthIdentityRepository(db.get_db())


def get_oauth_service() -> OAuthService:
    return OAuthService(
        get_user_repo(),
        get_auth_identity_repo(),
        get_settings(),
    )


def get_entitlements_service() -> EntitlementsService:
    # Resolve the Mongo handle LAZILY — only when a count actually runs.
    # Constructing the service must not touch the database: in soak mode the
    # quota check returns before counting, and the HTTP unit tests build the
    # app without a Mongo client at all.
    async def count_receipts_this_month(user_id: str) -> int:
        return await default_receipt_counter(db.get_db())(user_id)

    return EntitlementsService(get_settings(), count_receipts_this_month)


_google_verifier: GooglePlayVerifier | None = None
_apple_verifier: AppleJwsVerifier | None = None


def get_subscription_repo() -> SubscriptionRepository:
    return SubscriptionRepository(db.get_db())


def get_event_repo() -> EventRepository:
    return EventRepository(db.get_db())


def get_engagement_service() -> EngagementService:
    # db resolves lazily inside the service per the Day 26 lesson.
    return EngagementService(db.get_db)


def get_billing_service() -> BillingService:
    # Verifiers are process-cached: they hold token / root-CA caches.
    global _google_verifier, _apple_verifier
    if _google_verifier is None:
        _google_verifier = GooglePlayVerifier(get_settings())
    if _apple_verifier is None:
        _apple_verifier = AppleJwsVerifier()
    return BillingService(
        get_user_repo(),
        get_subscription_repo(),
        get_settings(),
        _google_verifier,
        _apple_verifier,
    )


def get_upload_service() -> UploadService:
    return UploadService(s3_storage.get_storage(), get_settings())


def get_receipt_repo() -> ReceiptRepository:
    return ReceiptRepository(db.get_db())


def get_idempotency_repo() -> IdempotencyRepository:
    return IdempotencyRepository(db.get_db())


def get_job_queue() -> JobQueue:
    settings = get_settings()
    return MongoJobQueue(db.get_db(), default_max_attempts=settings.job_max_attempts)


def get_receipt_service() -> ReceiptService:
    return ReceiptService(
        get_receipt_repo(),
        get_idempotency_repo(),
        get_upload_service(),
        get_settings(),
        audit=get_audit_log_repo(),
        queue=get_job_queue(),
    )


def get_ocr_provider() -> OcrProvider:
    return build_ocr_provider(get_settings())


def get_analytics_repo() -> AnalyticsRepository:
    return AnalyticsRepository(db.get_db())


def get_account_repo() -> AccountRepository:
    return AccountRepository(db.get_db())


def get_account_service() -> AccountService:
    return AccountService(
        get_user_repo(),
        get_receipt_repo(),
        get_account_repo(),
        get_upload_service(),
    )
