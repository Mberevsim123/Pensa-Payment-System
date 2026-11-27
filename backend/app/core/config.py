"""Application settings, loaded from environment variables / .env."""
from __future__ import annotations

import base64
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True)

    app_name: str = "Pensa API"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["*"]

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/pensionpay"
    db_pool_size: int = 20
    db_max_overflow: int = 20
    db_echo: bool = False

    # Redis (optional: rate limiting falls back to in-memory when unset)
    redis_url: str | None = None

    # Auth
    jwt_secret: str = "change-me-in-production-please-32+chars"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    bcrypt_rounds: int = 12  # NFR: bcrypt work factor 12
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    max_pin_attempts: int = 5

    # Field encryption (AES-256-GCM) + blind index (HMAC-SHA256). 32-byte keys, base64.
    data_encryption_key: str = Field(default=base64.b64encode(b"0" * 32).decode())
    blind_index_key: str = Field(default=base64.b64encode(b"1" * 32).decode())

    # Providers: "sandbox" for local/dev, "paystack" for live payouts
    payment_provider: Literal["sandbox", "paystack"] = "sandbox"
    paystack_secret_key: str = ""
    paystack_webhook_secret: SecretStr = SecretStr("")
    paystack_base_url: str = "https://api.paystack.co"
    identity_provider: Literal["dojah", "mock", "sandbox"] = "dojah"
    dojah_environment: Literal["sandbox", "production"] = "sandbox"
    dojah_app_id: SecretStr = SecretStr("")
    dojah_secret_key: SecretStr = SecretStr("")
    dojah_webhook_secret: SecretStr = SecretStr("")
    # Full BVN lookup requires existing Dojah product entitlement. New accounts use Validate.
    dojah_bvn_product: Literal["validate", "full"] = "validate"
    dojah_timeout_seconds: float = Field(10, ge=1, le=30)
    dojah_max_response_bytes: int = Field(2_000_000, ge=1024, le=5_000_000)
    # One automatic retry for transport errors / 502 / 503 / 504 (idempotent GET lookups).
    dojah_max_retries: int = Field(1, ge=0, le=2)
    dojah_retry_backoff_seconds: float = Field(0.75, ge=0, le=5)
    # A verification attempt left PENDING longer than this (e.g. worker crash) is marked
    # interrupted and may be retried. Must exceed the worst-case provider call.
    kyc_attempt_ttl_seconds: int = Field(120, ge=30, le=600)
    kyc_consent_version: str = Field("2026-11-15", min_length=1, max_length=40)
    kyc_consent_days: int = Field(30, ge=1, le=365)
    kyc_match_threshold: float = Field(100, ge=90, le=100)
    kyc_mock_identities: SecretStr = SecretStr("")  # synthetic fixtures only; never read from an API request
    sms_provider: Literal["console", "africastalking"] = "console"
    africastalking_username: str = ""
    africastalking_api_key: SecretStr = SecretStr("")
    africastalking_sender_id: str = ""
    expo_push_url: str = "https://exp.host/--/api/v2/push/send"
    push_enabled: bool = False
    ussd_api_key: str = ""  # shared secret sent by the USSD gateway in X-USSD-Key

    # Business rules
    currency: str = "NGN"
    liveness_validity_days: int = 365
    liveness_challenge_ttl_seconds: int = 300
    min_payout_kobo: int = 100_00  # ₦100
    max_payout_kobo: int = 5_000_000_00  # ₦5,000,000 per transaction
    daily_payout_limit_kobo: int = 10_000_000_00
    disbursement_chunk_size: int = 500

    # Background workers (scheduler + notification dispatcher)
    run_background_jobs: bool = True
    scheduler_interval_seconds: int = 3600
    dispatcher_interval_seconds: int = 5

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def _kyc_configuration(self):
        if self.identity_provider == "dojah" and not (
            self.dojah_app_id.get_secret_value() and self.dojah_secret_key.get_secret_value()
        ):
            raise ValueError("Dojah requires DOJAH_APP_ID and DOJAH_SECRET_KEY; use IDENTITY_PROVIDER=mock locally")
        if self.is_production and (self.identity_provider != "dojah" or self.dojah_environment != "production"):
            raise ValueError("Production KYC requires IDENTITY_PROVIDER=dojah and DOJAH_ENVIRONMENT=production")
        if self.is_production and not self.redis_url:
            raise ValueError("Production requires REDIS_URL for shared rate limiting")
        if self.sms_provider == "africastalking" and not (
            self.africastalking_username and self.africastalking_api_key.get_secret_value()
        ):
            raise ValueError("Africa's Talking requires a username and API key")
        if self.is_production and (self.sms_provider != "africastalking" or self.africastalking_username == "sandbox"):
            raise ValueError("Production SMS requires a non-sandbox Africa's Talking account")
        if self.payment_provider == "paystack" and not self.paystack_secret_key:
            raise ValueError("PAYSTACK_SECRET_KEY is required for Paystack")
        if self.is_production and (self.payment_provider != "paystack" or not self.paystack_secret_key.startswith("sk_live_")):
            raise ValueError("Production payouts require Paystack and a live secret key")
        worst_case = (self.dojah_timeout_seconds * (self.dojah_max_retries + 1)
                      + self.dojah_retry_backoff_seconds * 1.5 * self.dojah_max_retries)
        if worst_case >= self.kyc_attempt_ttl_seconds:
            raise ValueError("DOJAH_TIMEOUT_SECONDS x (DOJAH_MAX_RETRIES + 1) plus backoff must be shorter than "
                             "KYC_ATTEMPT_TTL_SECONDS, or completed checks would be discarded as interrupted")
        return self

    def kyc_summary(self) -> dict:
        """Non-secret description of the active identity provider, for logs and readiness checks."""
        if self.identity_provider in {"mock", "sandbox"}:
            return {"provider": "mock", "environment": "sandbox"}
        return {"provider": "dojah", "environment": self.dojah_environment, "bvn_product": self.dojah_bvn_product,
                "webhook_signing": bool(self.dojah_webhook_secret.get_secret_value())}


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production:
        insecure = []
        if s.jwt_secret.startswith("change-me"):
            insecure.append("JWT_SECRET")
        if base64.b64decode(s.data_encryption_key) == b"0" * 32:
            insecure.append("DATA_ENCRYPTION_KEY")
        if base64.b64decode(s.blind_index_key) == b"1" * 32:
            insecure.append("BLIND_INDEX_KEY")
        if insecure:
            raise RuntimeError(f"Refusing to start in production with default secrets: {insecure}")
    return s


settings = get_settings()
