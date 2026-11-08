import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


async def test_initial_migration_creates_identity_tables(database) -> None:
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        )
        tables = {row[0] for row in rows}
    assert {"users", "sessions", "alembic_version"} <= tables


async def test_deleting_a_user_cascades_to_sessions(database) -> None:
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, password_hash) "
                "VALUES ('00000000-0000-0000-0000-000000000001', 'cascade@example.com', 'C', 'x')"
            )
        )
        await session.execute(
            text(
                "INSERT INTO sessions (id, user_id, token_hash, expires_at, last_seen_at) VALUES "
                "('00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001', "
                "'h', now(), now())"
            )
        )
    async with database.session() as session:
        await session.execute(text("DELETE FROM users WHERE email = 'cascade@example.com'"))
        remaining = await session.scalar(text("SELECT count(*) FROM sessions WHERE token_hash = 'h'"))
    assert remaining == 0
