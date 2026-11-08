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
