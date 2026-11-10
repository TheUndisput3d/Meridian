"""Worker loop: claims jobs, runs their handler under a heartbeat-renewed lease, records outcome."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg

from meridian.core import jobs
from meridian.core.db import Database
from meridian.core.logging import get_logger

log = get_logger(__name__)

Handler = Callable[[jobs.ClaimedJob], Awaitable[None]]


class PermanentJobError(Exception):
    """Raise from a handler when retrying cannot help (bad payload, missing row...)."""


class Worker:
    def __init__(
        self,
        db: Database,
        handlers: dict[str, Handler],
        *,
        listen_dsn: str | None = None,
        lease_seconds: float = 60,
        poll_seconds: float = 5,
        name: str | None = None,
    ) -> None:
        self.db = db
        self.handlers = handlers
        self.listen_dsn = listen_dsn
        self.lease = lease_seconds
        self.poll = poll_seconds
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self._wake = asyncio.Event()
        self._stopping = asyncio.Event()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()

    async def run_once(self) -> bool:
        """Claim and run one job. Returns False when there was nothing to do."""
        job = await jobs.claim(self.db, self.name, list(self.handlers), self.lease)
        if job is None:
            return False
        handler = self.handlers[job.kind]
        beat = asyncio.create_task(self._heartbeat(job))
        try:
            await handler(job)
        except asyncio.CancelledError:
            raise
        except PermanentJobError as error:
            log.warning("job.failed", job_id=str(job.id), kind=job.kind, error=str(error), retry=False)
            await jobs.fail(self.db, job, self.name, str(error), retry=False)
        except Exception as error:
            retry = await jobs.fail(self.db, job, self.name, f"{type(error).__name__}: {error}")
            log.exception("job.failed", job_id=str(job.id), kind=job.kind, retry=retry)
        else:
            await jobs.complete(self.db, job.id, self.name)
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        return True

    async def _heartbeat(self, job: jobs.ClaimedJob) -> None:
        while True:
            await asyncio.sleep(self.lease / 3)
            if not await jobs.heartbeat(self.db, job.id, self.name, self.lease):
                log.warning("job.lease_lost", job_id=str(job.id))
                return

    async def _listen(self) -> Any:
        if not self.listen_dsn:
            return None
        conn = await asyncpg.connect(self.listen_dsn)
        await conn.add_listener(jobs.JOBS_CHANNEL, lambda *_: self._wake.set())
        return conn

    async def run_forever(self) -> None:
        conn = await self._listen()
        log.info("worker.started", name=self.name, kinds=sorted(self.handlers))
        try:
            while not self._stopping.is_set():
                try:
                    worked = await self.run_once()
                except Exception:
                    log.exception("worker.loop_error")
                    worked = False
                if not worked:
                    self._wake.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), timeout=self.poll)
        finally:
            if conn is not None:
                await conn.close()
            log.info("worker.stopped", name=self.name)
