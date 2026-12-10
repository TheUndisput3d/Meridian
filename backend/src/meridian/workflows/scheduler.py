"""Periodic jobs without a separate scheduler service.

Each worker ticks every 30 seconds. A schedule is due once per *period* (a 2-minute bucket, or a local
calendar day after a set time); the first worker to insert (name, period) into ``schedule_runs`` enqueues
the job in the same transaction, so a period runs once however many workers there are.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from meridian.core import jobs
from meridian.core.db import Database
from meridian.core.logging import get_logger
from meridian.core.models import utcnow

log = get_logger(__name__)
EPOCH = datetime(2000, 1, 1, tzinfo=ZoneInfo("UTC"))


@dataclass(frozen=True)
class Schedule:
    name: str
    job_kind: str
    every: timedelta | None = None  # interval schedules
    daily_at: time | None = None  # once a day, at or after this local time
    payload: dict[str, Any] = field(default_factory=dict)

    def period(self, now: datetime, tz: ZoneInfo) -> str | None:
        """The period ``now`` falls in, or None if the schedule is not due yet."""
        if self.every is not None:
            return str(int((now - EPOCH) // self.every))
        if self.daily_at is not None:
            local = now.astimezone(tz)
            return local.date().isoformat() if local.time() >= self.daily_at else None
        return None


_CLAIM = text(
    "INSERT INTO schedule_runs (name, period, created_at) VALUES (:name, :period, now()) "
    "ON CONFLICT DO NOTHING RETURNING name"
)


class Scheduler:
    def __init__(
        self,
        db: Database,
        schedules: list[Schedule],
        zone: Callable[[], Awaitable[ZoneInfo]],
        *,
        clock: Callable[[], datetime] = utcnow,
        interval: float = 30.0,
    ) -> None:
        self.db = db
        self.schedules = schedules
        # Asked on every tick: the owner's timezone is their calendar's, and that can change.
        self.zone = zone
        self.clock = clock
        self.interval = interval
        self._stop = asyncio.Event()

    async def tick(self) -> list[str]:
        """Enqueue every schedule that is due and not yet run this period; returns their names."""
        now = self.clock()
        daily = any(schedule.daily_at is not None for schedule in self.schedules)
        tz = await self.zone() if daily else EPOCH.tzinfo
        assert isinstance(tz, ZoneInfo)
        started = []
        for schedule in self.schedules:
            period = schedule.period(now, tz)
            if period is None:
                continue
            async with self.db.session() as session:
                claimed = await session.scalar(_CLAIM, {"name": schedule.name, "period": period})
                if claimed:
                    await jobs.enqueue(session, schedule.job_kind, dict(schedule.payload), max_attempts=1)
                    started.append(schedule.name)
        if started:
            log.info("scheduler.enqueued", schedules=started)
        return started

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception as error:  # a broken tick must not stop the worker
                log.warning("scheduler.tick_failed", error=str(error))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
