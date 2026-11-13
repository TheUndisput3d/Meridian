import asyncio

import pytest
from sqlalchemy import select, text

from meridian.core import jobs
from meridian.core.jobs import Job
from meridian.core.worker import PermanentJobError, Worker

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(clean_database):
    return clean_database


async def add(db, kind="echo", payload=None, **kw):
    async with db.session() as session:
        return await jobs.enqueue(session, kind, payload or {}, **kw)


async def status(db, job_id):
    async with db.session() as session:
        return await session.get(Job, job_id)


async def test_enqueue_is_part_of_the_callers_transaction(db) -> None:
    async def enqueue_then_fail() -> None:
        async with db.session() as session:
            await jobs.enqueue(session, "echo", {})
            raise RuntimeError("rollback")

    with pytest.raises(RuntimeError):
        await enqueue_then_fail()
    assert await jobs.claim(db, "w", ["echo"], 30) is None


async def test_each_job_is_claimed_by_exactly_one_worker(db) -> None:
    ids = {await add(db, payload={"n": i}) for i in range(5)}
    claims = await asyncio.gather(*(jobs.claim(db, f"w{i}", ["echo"], 30) for i in range(8)))
    claimed = [c.id for c in claims if c]
    assert sorted(map(str, claimed)) == sorted(map(str, ids))


async def test_expired_lease_makes_a_job_claimable_again(db) -> None:
    job_id = await add(db)
    first = await jobs.claim(db, "dead-worker", ["echo"], 30)
    assert first is not None
    assert await jobs.claim(db, "w2", ["echo"], 30) is None
    async with db.session() as session:
        await session.execute(text("UPDATE jobs SET lease_expires_at = now() - interval '1 second'"))
    second = await jobs.claim(db, "w2", ["echo"], 30)
    assert second is not None
    assert second.id == job_id
    assert second.attempts == 2
    # The dead worker can no longer complete or extend it.
    assert not await jobs.heartbeat(db, job_id, "dead-worker", 30)


async def test_delayed_jobs_wait_until_due(db) -> None:
    from datetime import timedelta

    await add(db, delay=timedelta(minutes=5))
    assert await jobs.claim(db, "w", ["echo"], 30) is None


async def test_worker_runs_handler_and_completes(db) -> None:
    seen = []

    async def handler(job):
        seen.append(job.payload["n"])

    job_id = await add(db, payload={"n": 7})
    worker = Worker(db, {"echo": handler})
    assert await worker.run_once()
    assert seen == [7]
    assert (await status(db, job_id)).status == "done"
    assert not await worker.run_once()


async def test_failures_retry_with_backoff_then_fail(db) -> None:
    async def boom(job):
        raise ValueError("nope")

    job_id = await add(db, max_attempts=2)
    worker = Worker(db, {"echo": boom})
    await worker.run_once()
    row = await status(db, job_id)
    assert row.status == "queued"
    assert "ValueError: nope" in row.last_error
    async with db.session() as session:
        await session.execute(text("UPDATE jobs SET run_after = now()"))
    await worker.run_once()
    assert (await status(db, job_id)).status == "failed"


async def test_permanent_errors_are_not_retried(db) -> None:
    async def bad(job):
        raise PermanentJobError("missing run")

    job_id = await add(db)
    await Worker(db, {"echo": bad}).run_once()
    assert (await status(db, job_id)).status == "failed"


async def test_worker_only_claims_kinds_it_handles(db) -> None:
    await add(db, kind="other")
    assert not await Worker(db, {"echo": lambda job: asyncio.sleep(0)}).run_once()
    async with db.session() as session:
        assert (await session.scalars(select(Job.status))).all() == ["queued"]


async def test_notify_wakes_a_listening_worker(db, migrated_url) -> None:
    done = asyncio.Event()

    async def handler(job):
        done.set()

    dsn = migrated_url.replace("postgresql+asyncpg://", "postgresql://")
    worker = Worker(db, {"echo": handler}, listen_dsn=dsn, poll_seconds=60)
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.5)  # let it go idle and start listening
    await add(db)
    await asyncio.wait_for(done.wait(), timeout=5)  # far below the 60 s poll interval
    worker.stop()
    await task
