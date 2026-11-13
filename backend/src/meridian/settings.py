"""Application settings, loaded from the environment (and an optional .env file)."""

from __future__ import annotations

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "demo", "production"]

# Deliberately public: only accepted in development/test, rejected by the validator below.
_DEV_SECRET = "dev-only-insecure-secret-change-me-0000000000"  # noqa: S105


class Settings(BaseSettings):
    """All runtime configuration. Every field maps to an upper-case environment variable."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    environment: Environment = "development"
    log_level: str = "INFO"
    log_json: bool = False

    database_url: SecretStr = SecretStr("postgresql+asyncpg://meridian:meridian@localhost:5432/meridian")
    database_pool_size: int = Field(default=5, ge=1, le=50)

    # Signs session cookies, CSRF tokens and approval tokens. Must be long and random outside dev/test.
    secret_key: SecretStr = SecretStr(_DEV_SECRET)

    public_base_url: str = "http://localhost:8080"

    # IANA timezone used for "today", working hours and dates until the owner sets a profile.
    owner_timezone: str = "UTC"

    # Google: "real" uses the connected account; "demo" uses the built-in FakeGoogle persona.
    google_mode: Literal["demo", "real"] = "real"

    # The first-party MCP servers (see config/mcp_servers.yaml) and the token that authorises callers.
    mcp_hub_url: str = "http://mcp-hub:8100"
    mcp_service_token: SecretStr | None = None

    # Spending caps for paid model providers (USD). Enforced before every paid call.
    budget_per_run_usd: Decimal = Decimal("0.50")
    budget_daily_usd: Decimal = Decimal("2.00")
    budget_monthly_usd: Decimal = Decimal("20.00")

    @model_validator(mode="after")
    def _require_real_secret_outside_dev(self) -> Settings:
        secret = self.secret_key.get_secret_value()
        weak = secret == _DEV_SECRET or len(secret) < 32
        if self.environment in {"production", "demo"} and weak:
            raise ValueError("SECRET_KEY must be set to a random value of at least 32 characters")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def asyncpg_dsn(self) -> str:
        """The database URL in plain libpq form, for raw asyncpg connections (LISTEN)."""
        return self.database_url.get_secret_value().replace("postgresql+asyncpg://", "postgresql://", 1)

    def provider_env(self) -> dict[str, str]:
        """Environment used to find model provider credentials: .env values, overridden by the process env."""
        values: dict[str, str] = {}
        if self.environment != "test" and Path(".env").is_file():
            values.update({k: v for k, v in dotenv_values(".env").items() if v is not None})
        values.update(os.environ)
        return values

    @property
    def allow_paid_models(self) -> bool:
        """Tests can never call a paid provider, whatever keys happen to be in the environment."""
        return self.environment != "test"


@lru_cache
def get_settings() -> Settings:
    return Settings()
