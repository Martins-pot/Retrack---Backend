"""Dependency providers.

Thin factories wiring repositories, adapters, and services to live config and
a Mongo handle. Used as FastAPI ``Depends``; overridden directly in tests.
"""

from __future__ import annotations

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
from app.repositories.idempotency_repo import IdempotencyRepository
from app.repositories.password_reset_repo import PasswordResetRepository
from app.repositories.receipt_repo import ReceiptRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.user_repo import UserRepository
from app.services.account_service import AccountService
from app.services.auth_service import AuthService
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
