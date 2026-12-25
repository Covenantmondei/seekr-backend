from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_SECRET = "dev-insecure-secret-key-change-in-production-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Seekr RMS API"
    app_version: str = "0.1.0"
    environment: Literal["dev", "test", "prod"] = "dev"
    debug: bool = False
    api_prefix: str = "/api"

    database_url: str = "sqlite:///./seekr.db"

    jwt_secret_key: str = DEFAULT_DEV_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1)
    refresh_token_expire_days: int = Field(default=7, ge=1)

    password_reset_otp_expire_minutes: int = Field(default=10, ge=1)
    password_reset_otp_length: int = Field(default=6, ge=4, le=10)
    password_reset_otp_max_attempts: int = Field(default=5, ge=1)
    invitation_expire_days: int = Field(default=7, ge=1)

    frontend_url: str = "http://localhost:3000"

    brevo_api_key: str = ""
    brevo_sender_email: str = ""
    brevo_sender_name: str = "Seekr"
    brevo_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    cloudinary_cloud_name: str = ""
    cloudinary_api_key: str = ""
    cloudinary_api_secret: str = ""
    cloudinary_folder: str = "seekr"
    cloudinary_signed_url_ttl: int = Field(default=300, ge=30, le=3600)

    max_resume_size_mb: int = Field(default=5, ge=1, le=50)
    max_logo_size_mb: int = Field(default=2, ge=1, le=20)

    redis_url: str = ""
    celery_task_always_eager: bool = False

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    screening_prompt_version: str = "v1"
    screening_max_retries: int = Field(default=3, ge=0, le=10)
    screening_max_cv_chars: int = Field(default=25000, ge=1000, le=100000)

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://127.0.0.1:8000/api/integrations/google/callback"
    token_encryption_key: str = ""

    rate_limit_enabled: bool = True

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @property
    def max_resume_size_bytes(self) -> int:
        return self.max_resume_size_mb * 1024 * 1024

    @property
    def max_logo_size_bytes(self) -> int:
        return self.max_logo_size_mb * 1024 * 1024

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @model_validator(mode="after")
    def validate_required_secrets(self) -> "Settings":
        if self.environment == "prod":
            if self.jwt_secret_key == DEFAULT_DEV_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a random secret of at least "
                    "32 characters in prod."
                )
            if self.debug:
                raise ValueError("DEBUG must be false in production.")
            if any(origin.strip() == "*" for origin in self.cors_origins):
                raise ValueError("CORS_ORIGINS cannot contain '*' in production.")
        if self.environment != "test":
            missing_cloudinary = [
                name
                for name, val in (
                    ("CLOUDINARY_CLOUD_NAME", self.cloudinary_cloud_name),
                    ("CLOUDINARY_API_KEY", self.cloudinary_api_key),
                    ("CLOUDINARY_API_SECRET", self.cloudinary_api_secret),
                )
                if not val.strip()
            ]
            if missing_cloudinary:
                raise ValueError(
                    "Missing required Cloudinary environment variables: "
                    f"{', '.join(missing_cloudinary)}"
                )
            missing_brevo = [
                name
                for name, val in (
                    ("BREVO_API_KEY", self.brevo_api_key),
                    ("BREVO_SENDER_EMAIL", self.brevo_sender_email),
                )
                if not val.strip()
            ]
            if missing_brevo:
                raise ValueError(
                    f"Missing required Brevo environment variables: {', '.join(missing_brevo)}"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
