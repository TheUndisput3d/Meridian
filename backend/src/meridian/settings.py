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

from meridian.core.crypto import TokenCipher
from meridian.google.oauth import OAuthClient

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

    # IANA timezone for "today", dates and the brief when there is no Google Calendar to ask and
    # the owner's profile names none. With a calendar connected, its timezone is the owner's clock.
    owner_timezone: str = "UTC"
    # How often threads awaiting a reply are checked.
    followup_check_minutes: int = Field(default=2, ge=1, le=60)
    # The owner's local time for the scheduled daily brief, e.g. "08:00"; empty turns it off.
    # It runs the agents in the default mode, so in a paid mode it costs a little every day.
    daily_brief_at: str = Field(default="", pattern=r"^$|^([01]\d|2[0-3]):[0-5]\d$")

    # Documents: local embeddings (fastembed, ONNX on CPU) and a cross-encoder reranker. "hash" is an
    # offline, lexical-only fallback (used by the tests); "none" turns reranking off.
    knowledge_embedder: Literal["fastembed", "hash"] = "fastembed"
    knowledge_reranker: Literal["fastembed", "none"] = "fastembed"
    # Where fastembed keeps model files (the Docker image ships them in /app/models).
    model_cache_dir: str = ""

    # Google: "real" uses the connected account; "demo" uses the built-in FakeGoogle persona.
    google_mode: Literal["demo", "real"] = "real"

    # Google OAuth client ("Web application") from Google Cloud Console; see docs/google-setup.md.
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    # Signs the owner's approval of outward actions for the MCP servers (shared with mcp-hub only).
    approval_signing_key: SecretStr | None = None
    # Encrypts stored Google refresh tokens: 32 bytes, url-safe base64 (`make env` generates it).
    token_encryption_key: SecretStr | None = None

    # The first-party MCP servers (see config/mcp_servers.yaml) and the token that authorises callers.
    mcp_hub_url: str = "http://mcp-hub:8100"
    mcp_service_token: SecretStr | None = None

    # OpenTelemetry traces (Phoenix): OTLP/HTTP base URL, e.g. http://phoenix:6006. Empty = off.
    tracing_endpoint: str = ""
    # Also record short previews of goals, tool arguments and answers in spans (own machine only).
    tracing_content: bool = False

    # Folder with agent eval result files (evals/results), shown on the Evals page.
    evals_results_dir: str = ""

    # Serve Meridian's read-only tools at /api/mcp for other MCP clients (personal access tokens).
    external_mcp_enabled: bool = False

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
        if self.environment == "production" and self.token_encryption_key is None:
            raise ValueError("TOKEN_ENCRYPTION_KEY must be set (make env generates one)")
        return self

    @property
    def google_redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/api/google/callback"

    @property
    def google_oauth_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    def google_oauth_client(self) -> OAuthClient | None:
        if not self.google_client_id or self.google_client_secret is None:
            return None
        return OAuthClient(
            self.google_client_id, self.google_client_secret.get_secret_value(), self.google_redirect_uri
        )

    def token_cipher(self) -> TokenCipher:
        if self.token_encryption_key is not None:
            return TokenCipher.from_text(self.token_encryption_key.get_secret_value())
        # Development and tests only (production requires an explicit key, checked above).
        return TokenCipher.derived(self.secret_key.get_secret_value(), "token-encryption")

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
