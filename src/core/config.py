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
    email_backend: Literal["console"] = "console"

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.environment == "prod" and (
            self.jwt_secret_key == DEFAULT_DEV_SECRET or len(self.jwt_secret_key) < 32
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be set to a random secret of at least 32 characters in prod."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
