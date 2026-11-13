"""A durable job queue on Postgres.

- ``enqueue`` inserts a job inside the caller's transaction (so a job exists if and only if the
  work that requested it committed) and NOTIFYs workers on commit.
- ``claim`` takes the oldest due job with ``FOR UPDATE SKIP LOCKED`` and leases it. A job whose
  lease expired (its worker died) becomes claimable again.
- Handlers must be idempotent: a job can run more than once after a crash.
- Failures retry with exponential backoff up to ``max_attempts``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base, Database
from meridian.core.models import CreatedAt, UUIDPrimaryKey

JOBS_CHANNEL = "meridian_jobs"


class Job(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "jobs"

    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    delay: timedelta | None = None,
    max_attempts: int = 3,
) -> uuid.UUID:
    job = Job(kind=kind, payload=payload, max_attempts=max_attempts)
    if delay:
        job.run_after = func.now() + delay
    session.add(job)
    await session.flush()
    await session.execute(text("SELECT pg_notify(:channel, :kind)"), {"channel": JOBS_CHANNEL, "kind": kind})
    return job.id


_CLAIM = text(
    """
    UPDATE jobs
       SET status = 'running',
           locked_by = :worker,
           lease_expires_at = now() + make_interval(secs => :lease),
           attempts = attempts + 1
     WHERE id = (
            SELECT id FROM jobs
             WHERE kind = ANY(:kinds)
               AND ((status = 'queued' AND run_after <= now())
                    OR (status = 'running' AND lease_expires_at < now()))
             ORDER BY run_after, created_at
             FOR UPDATE SKIP LOCKED
             LIMIT 1)
    RETURNING id, kind, payload, attempts, max_attempts
    """
)


async def claim(db: Database, worker: str, kinds: list[str], lease_seconds: float) -> ClaimedJob | None:
    async with db.session() as session:
        row = (
            await session.execute(_CLAIM, {"worker": worker, "kinds": kinds, "lease": lease_seconds})
        ).first()
    if row is None:
        return None
    return ClaimedJob(
        id=row.id, kind=row.kind, payload=row.payload, attempts=row.attempts, max_attempts=row.max_attempts
    )


async def heartbeat(db: Database, job_id: uuid.UUID, worker: str, lease_seconds: float) -> bool:
    """Extend the lease. Returns False if the job was taken over by another worker."""
    async with db.session() as session:
        result = await session.execute(
            text(
                "UPDATE jobs SET lease_expires_at = now() + make_interval(secs => :lease) "
                "WHERE id = :id AND locked_by = :worker AND status = 'running'"
            ),
            {"id": job_id, "worker": worker, "lease": lease_seconds},
        )
    return bool(getattr(result, "rowcount", 0))


async def complete(db: Database, job_id: uuid.UUID, worker: str) -> None:
    async with db.session() as session:
        await session.execute(
            text(
                "UPDATE jobs SET status = 'done', finished_at = now(), lease_expires_at = NULL "
                "WHERE id = :id AND locked_by = :worker"
            ),
            {"id": job_id, "worker": worker},
        )


def backoff(attempt: int) -> timedelta:
    return timedelta(seconds=min(300, 5 * 2 ** (attempt - 1)))


async def fail(db: Database, job: ClaimedJob, worker: str, error: str, *, retry: bool = True) -> bool:
    """Record a failure. Returns True if the job will be retried."""
    will_retry = retry and job.attempts < job.max_attempts
    async with db.session() as session:
        if will_retry:
            await session.execute(
                text(
                    "UPDATE jobs SET status = 'queued', last_error = :error, locked_by = NULL, "
                    "lease_expires_at = NULL, run_after = now() + make_interval(secs => :delay) "
                    "WHERE id = :id AND locked_by = :worker"
                ),
                {
                    "id": job.id,
                    "worker": worker,
                    "error": error[:4000],
                    "delay": backoff(job.attempts).total_seconds(),
                },
            )
        else:
            await session.execute(
                text(
                    "UPDATE jobs SET status = 'failed', last_error = :error, finished_at = now(), "
                    "lease_expires_at = NULL WHERE id = :id AND locked_by = :worker"
                ),
                {"id": job.id, "worker": worker, "error": error[:4000]},
            )
    return will_retry
