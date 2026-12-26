"""Application configuration loaded from environment variables."""

from __future__ import annotations

from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_ENVIRONMENTS: frozenset[str] = frozenset({"development", "dev", "test", "local"})
_DEV_JWT_DEFAULT = "dev-only-change-me-in-production-32bytes-minimum"
_DEV_ENC_DEFAULT = "dev-only-fernet-or-32byte-base64-key-change-me"
_WEAK_SECRET_PREFIXES: tuple[str, ...] = (
    "dev-only-",
    "uat-change-me-",
    "ci-staging-",
    "changeme",
    "secret",
)


class Settings(BaseSettings):
    """Typed runtime settings for KaryaHR FastAPI service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "KaryaHR API"
    api_v1_prefix: str = "/api/v1"

    database_url: str = (
        "postgresql+asyncpg://karyahr_app:karyahr_app_dev_secret@localhost:6432/karyahr"
    )
    migration_database_url: str = (
        "postgresql+asyncpg://karyahr_migrator:karyahr_migrator_dev_secret@localhost:5432/karyahr"
    )

    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"

    jwt_secret_key: str = Field(
        default=_DEV_JWT_DEFAULT,
        min_length=32,
    )
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 7
    privileged_refresh_token_ttl_hours: int = 8

    # Base64-encoded 32-byte key or deterministic dev key
    envelope_encryption_key: str = Field(
        default=_DEV_ENC_DEFAULT,
        min_length=32,
    )
    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool | None = None
    trusted_proxy_cidrs: list[str] = [
        "127.0.0.1/32",
        "::1/128",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    ]

    email_transport: str = "log"
    ses_from_email: str = ""
    ses_region: str = "[REDACTED]"
    public_app_url: str = "http://127.0.0.1:43127"
    mail_outbox_path: str = ""
    allowed_hosts: list[str] = []

    s3_upload_bucket: str = ""
    s3_region: str = ""
    selfie_storage_dir: str = "var/karyahr-selfies"
    dpdp_notice_version: str = "2026-12-01"
    sso_redirect_path: str = "/login/sso/callback"

    @property
    def is_dev_env(self) -> bool:
        return self.app_env.strip().lower() in _DEV_ENVIRONMENTS

    @property
    def use_secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return not self.is_dev_env

    @property
    def public_app_host(self) -> str:
        return (urlparse(self.public_app_url).hostname or "").strip().lower()

    @property
    def sso_redirect_uri(self) -> str:
        return f"{self.public_app_url.rstrip('/')}{self.sso_redirect_path}"

    @model_validator(mode="after")
    def _reject_dev_secrets_outside_dev(self) -> Settings:
        """Fail closed at startup if staging/prod boots with missing or weak secrets."""
        if self.is_dev_env:
            return self
        jwt_key = self.jwt_secret_key.strip()
        enc_key = self.envelope_encryption_key.strip()
        if not jwt_key or jwt_key.lower().startswith(_WEAK_SECRET_PREFIXES) or len(jwt_key) < 32:
            raise ValueError(
                f"Refusing to start in APP_ENV='{self.app_env}' without a strong JWT_SECRET_KEY."
            )
        if not enc_key or enc_key.lower().startswith(_WEAK_SECRET_PREFIXES) or len(enc_key) < 32:
            raise ValueError(
                f"Refusing to start in APP_ENV='{self.app_env}' without a strong ENVELOPE_ENCRYPTION_KEY."
            )
        if "karyahr_app_dev_secret" in self.database_url or "karyahr_migrator_dev_secret" in self.database_url:
            raise ValueError(
                f"Refusing to start in APP_ENV='{self.app_env}' with default database passwords."
            )
        if self.app_env.strip().lower() in {"production", "prod"}:
            db_url = self.database_url.lower()
            if "ssl=require" not in db_url and "sslmode=require" not in db_url:
                raise ValueError("Production DATABASE_URL must require TLS (sslmode=require).")
            if not self.redis_url.startswith("rediss://"):
                raise ValueError("Production REDIS_URL must use rediss://.")
        return self


settings = Settings()
