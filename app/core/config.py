"""Environment-backed application configuration."""

from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PaymentScenario = Literal[
    "success",
    "fail",
    "duplicate_webhook",
    "late_after_expiry",
]


def normalize_database_url(url: str) -> str:
    """Convert PostgreSQL URLs to SQLAlchemy's asyncpg driver URL."""
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url.removeprefix("postgresql://")
    return url


class Settings(BaseSettings):
    """Runtime configuration populated from environment variables."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    database_url: str = "postgresql+asyncpg://pulseseat:pulseseat@localhost:5432/pulseseat"
    database_ssl: bool = False
    redis_url: str = "redis://localhost:6379/0"
    seat_hold_ttl_seconds: int = Field(default=300, gt=0)
    payment_webhook_secret: str = "local-development-webhook-secret"
    payment_webhook_delay_seconds: float = Field(default=1.0, ge=0)
    payment_scenario: PaymentScenario = "success"
    admin_token: str = ""

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_postgres_url(cls, value: str) -> str:
        return normalize_database_url(value)


settings = Settings()
