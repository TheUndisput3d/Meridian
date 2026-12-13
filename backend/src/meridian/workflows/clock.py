"""The owner's clock for work that no conversation started (the daily brief).

A conversation takes its timezone from the calendar at the start of each run (see the agent runner).
Scheduled work needs the same clock without a run: "08:00" for the brief means 08:00 where the owner
is, which is what their Google Calendar says, not what the server is set to.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from meridian.core.db import Database
from meridian.core.models import utcnow
from meridian.mcp_host.hub_client import HubClient
from meridian.memory import service as memory

# The scheduler asks every 30 seconds; the calendar is asked this often.
KEEP = timedelta(minutes=15)


def named(timezone: object) -> ZoneInfo | None:
    if not isinstance(timezone, str) or not timezone:
        return None
    try:
        return ZoneInfo(timezone)
    except (KeyError, ValueError):
        return None


class OwnerClock:
    def __init__(
        self,
        db: Database,
        hub: HubClient | None,
        fallback: str,
        *,
        keep: timedelta = KEEP,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self.db = db
        self.hub = hub
        self.fallback = fallback
        self.keep = keep
        self.now = now
        self._asked: datetime | None = None
        self._calendar: ZoneInfo | None = None

    async def zone(self) -> ZoneInfo:
        """The calendar's timezone; without a calendar, the owner's profile, then the app's setting.

        An answer is kept when a later question fails: a calendar that cannot be reached for a
        minute must not move the owner to another timezone (and the brief to another hour).
        """
        now = self.now()
        if self.hub is not None and (self._asked is None or now - self._asked >= self.keep):
            self._asked = now
            self._calendar = await self._ask() or self._calendar
        if self._calendar is not None:
            return self._calendar
        async with self.db.session() as session:
            profile = await memory.get_profile(session)
        return named(profile.timezone) or named(self.fallback) or ZoneInfo("UTC")

    async def _ask(self) -> ZoneInfo | None:
        assert self.hub is not None
        try:
            answer = await self.hub.call("calendar", "clock", {})
        except Exception:  # not connected, or the tools service is down
            return None
        return named(answer.get("timezone"))
