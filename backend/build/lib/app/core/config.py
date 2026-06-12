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

    # --- Email ---
    email_backend: Literal["console", "brevo"] = "console"
    brevo_api_key: str = ""
    email_from: str = "no-reply@receipts.local"
    email_from_name: str = "Receipt Scanner"
    email_verification_ttl_seconds: int = 86400

    # --- OCR ---
    ocr_provider: str = "tesseract"
    google_vision_api_key: str = ""
    google_vision_endpoint: str = "https://vision.googleapis.com/v1/images:annotate"
    ocr_timeout_seconds: int = 30
    ocr_review_threshold: float = 0.6
    ocr_fallback_enabled: bool = False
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
