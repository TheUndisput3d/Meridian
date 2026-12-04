"""Shared fixtures.

Integration tests start one Postgres (pgvector) container per test session and run the
Alembic migrations against it. They are skipped when Docker is unavailable.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

os.environ.setdefault("ENVIRONMENT", "test")

BACKEND = Path(__file__).resolve().parents[1]
PG_IMAGE = "pgvector/pgvector:pg17"


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    if shutil.which("docker") is None:
        pytest.skip("Docker is required for integration tests")
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(PG_IMAGE, username="meridian", password="meridian", dbname="meridian") as pg:
        url = pg.get_connection_url().replace("postgresql+psycopg2://", "postgresql+asyncpg://")
        yield url.replace("postgresql://", "postgresql+asyncpg://", 1) if "+asyncpg" not in url else url


@pytest.fixture(scope="session")
def migrated_url(postgres_url: str) -> str:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", postgres_url)
    command.upgrade(cfg, "head")
    return postgres_url


@pytest.fixture
async def database(migrated_url: str) -> AsyncIterator:
    from meridian.core.db import Database

    db = Database(migrated_url, pool_size=2)
    yield db
    await db.dispose()


@pytest.fixture
async def clean_database(database):
    """A migrated database with all application rows removed before the test."""
    from sqlalchemy import text

    async with database.session() as session:
        await session.execute(
            text(
                "TRUNCATE users, sessions, usage_ledger, jobs, conversations, google_accounts, "
                "notifications, proposals, action_log, followups, schedule_runs, "
                "profile, contact_aliases, facts, documents, mcp_integrations, role_overrides, "
                "personal_tokens "
                "RESTART IDENTITY CASCADE"
            )
        )
    return database


@pytest.fixture
async def client(clean_database):
    """An HTTP client for the API, backed by the test database."""
    import httpx
    from pydantic import SecretStr

    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(_env_file=None, environment="test", secret_key=SecretStr("t" * 48))
    app = create_app(settings, database=clean_database)
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        yield http


PROVIDER_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "OLLAMA_MODEL",
    "OLLAMA_BASE_URL",
)


@pytest.fixture
async def authed_client(client, monkeypatch):
    """An API client signed in as the owner, with no model provider keys in the environment."""
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
    response = await client.post(
        "/api/auth/setup",
        json={"email": "owner@example.com", "display_name": "Owner", "password": "a-long-enough-password"},
    )
    assert response.status_code == 201, response.text
    client.headers["x-csrf-token"] = client.cookies["meridian_csrf"]
    return client
