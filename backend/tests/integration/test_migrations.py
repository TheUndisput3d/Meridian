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


def test_0014_carries_earlier_conversations_into_the_transcript(migrated_url: str) -> None:
    """Chats from before the transcript existed keep their history: each message becomes an entry,
    and a message and its answer land in the same turn."""
    import asyncio
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from meridian.agents.transcript import turns
    from meridian.conversations.transcript import DbTranscript
    from meridian.core.db import Database

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", migrated_url)
    conversation = "00000000-0000-0000-0000-0000000000c1"
    run_1, run_2, lost = (f"00000000-0000-0000-0000-0000000000a{n}" for n in (1, 2, 3))

    async def seed() -> None:
        db = Database(migrated_url, pool_size=1)
        async with db.session() as session:
            await session.execute(
                text("INSERT INTO conversations (id, title) VALUES (:c, 'old chat')"), {"c": conversation}
            )
            rows = [
                ("user", "write a poem about love", run_1, 1),
                ("assistant", "Roses are red.", run_1, 2),
                ("user", "send it to maya@mail.example", run_2, 3),
                ("assistant", "", run_2, 4),  # a failed answer: nothing to carry over
                ("assistant", "an answer whose question is gone", lost, 5),
            ]
            for role, content, run, minute in rows:
                await session.execute(
                    text(
                        "INSERT INTO messages (id, conversation_id, role, content, run_id, meta, created_at) "
                        "VALUES (gen_random_uuid(), :c, :role, :content, :run, '{}', "
                        "now() - make_interval(mins => 10 - :minute))"
                    ),
                    {"c": conversation, "role": role, "content": content, "run": run, "minute": minute},
                )
        await db.dispose()

    async def read() -> list[tuple[str, str, str]]:
        import uuid

        db = Database(migrated_url, pool_size=1)
        transcript = await DbTranscript.open(db, uuid.UUID(conversation), uuid.uuid4())
        found = [
            (t.run, str(t.user.data["text"]) if t.user else "", t.reply) for t in turns(transcript.entries())
        ]
        async with db.session() as session:
            await session.execute(text("DELETE FROM conversations WHERE id = :c"), {"c": conversation})
        await db.dispose()
        return found

    command.downgrade(cfg, "0013")
    try:
        asyncio.run(seed())
    finally:
        command.upgrade(cfg, "head")
    assert asyncio.run(read()) == [
        (run_1, "write a poem about love", "Roses are red."),
        (run_2, "send it to maya@mail.example", ""),
    ]
