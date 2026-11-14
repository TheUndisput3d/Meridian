"""Run events: written by the worker, persisted in Postgres, streamed to browsers over SSE.

Persisting every event means a browser can reconnect (or open the run later) and replay the
stream from any sequence number. NOTIFY on insert wakes the API's single shared listener, which
fans out to the SSE streams waiting on that run.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections import defaultdict
from collections.abc import Iterator
from typing import Any

import asyncpg
from sqlalchemy import func, select, text

from meridian.conversations.models import RunEvent
from meridian.core.db import Database
from meridian.core.logging import get_logger

EVENTS_CHANNEL = "meridian_run_events"
log = get_logger(__name__)


class RunRecorder:
    """Appends events for one run. Coalesces text deltas so a token stream isn't a row per token."""

    def __init__(
        self, db: Database, run_id: uuid.UUID, *, flush_ms: int = 120, flush_chars: int = 400
    ) -> None:
        self.db = db
        self.run_id = run_id
        self._seq: int | None = None
        self._pending: dict[str, str] = {}  # stream key -> buffered text
        self._last_flush = time.monotonic()
        self._flush_s = flush_ms / 1000
        self._flush_chars = flush_chars
        self._lock = asyncio.Lock()

    async def _next_seq(self) -> int:
        if self._seq is None:
            async with self.db.session() as session:
                current = await session.scalar(
                    select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == self.run_id)
                )
            self._seq = int(current or 0)
        self._seq += 1
        return self._seq

    async def emit(self, type_: str, data: dict[str, Any] | None = None) -> None:
        async with self._lock:
            await self._flush_text()
            await self._write(type_, data or {})

    async def text(self, delta: str, *, stream: str = "answer") -> None:
        async with self._lock:
            self._pending[stream] = self._pending.get(stream, "") + delta
            due = time.monotonic() - self._last_flush >= self._flush_s
            if due or sum(map(len, self._pending.values())) >= self._flush_chars:
                await self._flush_text()

    async def flush(self) -> None:
        async with self._lock:
            await self._flush_text()

    async def _flush_text(self) -> None:
        pending, self._pending = self._pending, {}
        self._last_flush = time.monotonic()
        for stream, chunk in pending.items():
            if chunk:
                await self._write("message.delta", {"stream": stream, "text": chunk})

    async def _write(self, type_: str, data: dict[str, Any]) -> None:
        seq = await self._next_seq()
        async with self.db.session() as session:
            session.add(RunEvent(run_id=self.run_id, seq=seq, type=type_, data=data))
            await session.flush()
            await session.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {"channel": EVENTS_CHANNEL, "payload": str(self.run_id)},
            )


async def events_after(db: Database, run_id: uuid.UUID, after: int, limit: int = 500) -> list[RunEvent]:
    async with db.session() as session:
        rows = await session.scalars(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.seq > after)
            .order_by(RunEvent.seq)
            .limit(limit)
        )
        return list(rows)


class EventHub:
    """One LISTEN connection for the whole API process, fanning out wake-ups per run."""

    def __init__(self, dsn: str | None) -> None:
        self._dsn = dsn
        self._conn: Any = None
        self._waiters: dict[str, set[asyncio.Event]] = defaultdict(set)

    async def start(self) -> None:
        if self._dsn is None:
            return
        try:
            self._conn = await asyncpg.connect(self._dsn)
            await self._conn.add_listener(EVENTS_CHANNEL, self._on_notify)
        except (OSError, asyncpg.PostgresError):
            log.exception("event_hub.listen_failed")  # streams fall back to polling
            self._conn = None

    async def stop(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                await self._conn.close()

    def _on_notify(self, _conn: Any, _pid: int, _channel: str, payload: str) -> None:
        for event in self._waiters.get(payload, ()):
            event.set()

    @contextlib.contextmanager
    def subscribe(self, run_id: uuid.UUID) -> Iterator[Subscription]:
        """Listen for a run's new events for as long as the block runs.

        The subscription stays registered between waits, so a notification that arrives while the
        caller is reading events is not lost: call ``arm()`` before reading, then ``wait()``.
        """
        key = str(run_id)
        subscription = Subscription(polling=self._conn is None)
        self._waiters[key].add(subscription.event)
        try:
            yield subscription
        finally:
            self._waiters[key].discard(subscription.event)
            if not self._waiters[key]:
                self._waiters.pop(key, None)


class Subscription:
    def __init__(self, *, polling: bool) -> None:
        self.event = asyncio.Event()
        self._polling = polling

    def arm(self) -> None:
        """Forget earlier wake-ups. Call before reading events; anything after this wakes ``wait``."""
        self.event.clear()

    async def wait(self, max_wait: float) -> None:
        """Return when a new event arrived since ``arm()``, or after ``max_wait`` seconds.

        Without a LISTEN connection (tests, or if it failed), poll every second instead.
        """
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self.event.wait(), timeout=min(max_wait, 1.0) if self._polling else max_wait
            )
