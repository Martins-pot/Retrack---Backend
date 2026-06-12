"""Application configuration.

12-factor, environment-driven. A single cached ``Settings`` object is the only
place env vars are read; everything else receives configuration by injection.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- App ---
    app_env: Literal["local", "dev", "staging", "prod"] = "local"
    app_name: str = "receipt-backend"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "*"
    public_base_url: str = "http://localhost:8000"
    secret_key: str = "dev-insecure-secret-change-me-in-prod"

    # --- Auth / tokens ---
    access_token_ttl_seconds: int = 900  # 15 minutes
    refresh_token_ttl_seconds: int = 2592000  # 30 days
    password_reset_ttl_seconds: int = 3600  # 1 hour
    login_rate_limit: str = "5/minute"  # per client IP
    idempotency_ttl_seconds: int = 86400  # 24h replay window

    # --- Security headers ---
    # HSTS is only meaningful over HTTPS; enable behind TLS (prod) and leave off
    # for local HTTP so browsers are not pinned to https://localhost.
    hsts_enabled: bool = False

    # --- Mongo ---
    mongo_uri: str = "mongodb://mongo:27017/?replicaSet=rs0"
    mongo_db: str = "receipts"
    mongo_timeout_ms: int = 3000

    # --- Object storage (S3 protocol: MinIO local, R2/S3 in prod) ---
    s3_endpoint: str = "http://minio:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "receipts"
    s3_region: str = "us-east-1"
    s3_max_upload_bytes: int = 10485760  # 10 MiB
    s3_presign_expiry_seconds: int = 900  # 15 minutes
    # Public base for presigned URLs (scheme://host, no path). Empty → presign
    # against s3_endpoint (local/dev behavior unchanged).
    s3_public_endpoint: str = ""

    # --- Email ---
    email_backend: Literal["console", "brevo"] = "console"
    brevo_api_key: str = ""
    email_from: str = "no-reply@receipts.local"
    email_from_name: str = "Receipt Scanner"
    email_verification_ttl_seconds: int = 86400

    # --- OAuth sign-in (Google / Apple ID-token verification) ---
    # Comma-separated accepted audiences. Google: the WEB client id plus the
    # Android and iOS client ids. Apple: the app bundle id (and a Services ID
    # later, if web sign-in is ever added). Empty → that provider is disabled
    # and its endpoint returns a validation error.
    google_oauth_client_ids: str = ""
    apple_oauth_client_ids: str = ""

    # --- Entitlements / plans ---
    # Soak mode: False → every user is treated as premium, so the gate code
    # runs in production without ever blocking anyone. Flip to True only
    # after the store-billing sandbox matrix is clean (Day 33).
    entitlements_enforced: bool = False
    free_receipts_per_month: int = 25
    free_history_days: int = 90
    free_budget_slots: int = 1

    # --- Store billing ---
    google_play_package_name: str = "com.expensemanager.rectrack"
    # Path to a Google service-account JSON with androidpublisher access.
    # Empty → Google verification is disabled (endpoint returns a clean error).
    google_play_sa_json: str = ""
    apple_bundle_id: str = "com.expensemanager.rectrack"
    # Optional comma-separated allow-list of premium product ids; empty →
    # any active subscription on our package/bundle counts as premium.
    billing_premium_products: str = ""
    # Re-verify a Google-sourced premium on /plans/me only when expiry is
    # within this window AND the last check is older than the stale floor.
    billing_reconcile_window_days: int = 2
    billing_reconcile_stale_seconds: int = 21600  # 6h

    # --- OCR ---
    ocr_provider: str = "tesseract"
    google_vision_api_key: str = ""
    google_vision_endpoint: str = "https://vision.googleapis.com/v1/images:annotate"
    ocr_timeout_seconds: int = 30
    ocr_review_threshold: float = 0.6
    ocr_fallback_enabled: bool = False
    # Provider order for OCR_PROVIDER=chain. Unconfigured providers are
    # skipped (google without an API key stays dormant until the key lands).
    ocr_chain: str = "google,rapidocr,tesseract"
    paddle_lang: str = "en"
    tesseract_lang: str = "eng"

    # --- Background jobs / worker ---
    job_lease_seconds: int = 120
    job_max_attempts: int = 5
    job_poll_interval_seconds: float = 2.0
    job_retry_backoff_seconds: int = 30
    job_retry_backoff_cap_seconds: int = 3600

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def _require_strong_secret_in_prod(self) -> Settings:
        if self.is_prod and (
            len(self.secret_key) < 32 or self.secret_key.startswith("dev-")
        ):
            raise ValueError(
                "SECRET_KEY must be a strong value (>=32 chars, not the dev default) "
                "when APP_ENV=prod."
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"


@lru_cache
def get_settings() -> Settings:
    """Cached accessor so the env is parsed exactly once per process."""
    return Settings()
