from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from meridian.mcp_host.hub_client import HubCallError, HubClient
from meridian.memory import service as memory
from meridian.workflows.clock import OwnerClock
from meridian.workflows.scheduler import Schedule, Scheduler

pytestmark = pytest.mark.integration


class CalendarIn:
    """A tools service whose calendar is set to one timezone, and can be made to fail."""

    def __init__(self, timezone: str) -> None:
        self.timezone = timezone
        self.down = False
        self.asked = 0

    async def call(self, server: str, tool: str, arguments: dict) -> dict:
        assert (server, tool) == ("calendar", "clock")
        self.asked += 1
        if self.down:
            raise HubCallError("The Google tools service is not reachable", unreachable=True)
        return {"timezone": self.timezone, "now": "2027-01-11T08:01:00"}


async def test_the_owners_clock_is_the_calendars(clean_database, servers, google) -> None:
    google._profile = google._profile.model_copy(update={"timezone": "Asia/Kathmandu"})
    hub = HubClient("http://unused", None, in_process=servers)
    assert await OwnerClock(clean_database, hub, "UTC").zone() == ZoneInfo("Asia/Kathmandu")


async def test_without_a_calendar_it_is_the_profile_then_the_setting(clean_database) -> None:
    clock = OwnerClock(clean_database, None, "Europe/London")
    assert await clock.zone() == ZoneInfo("Europe/London")
    async with clean_database.session() as session:
        await memory.update_profile(session, {"timezone": "America/New_York"})
    assert await clock.zone() == ZoneInfo("America/New_York")


async def test_the_calendar_is_asked_now_and_then_and_its_answer_outlives_a_failure(clean_database) -> None:
    now = {"at": datetime(2027, 1, 11, 8, 0, tzinfo=UTC)}
    calendar = CalendarIn("Asia/Kathmandu")
    clock = OwnerClock(clean_database, calendar, "UTC", now=lambda: now["at"])  # type: ignore[arg-type]
    assert await clock.zone() == ZoneInfo("Asia/Kathmandu")
    now["at"] += timedelta(minutes=1)
    await clock.zone()
    assert calendar.asked == 1
    calendar.down = True
    now["at"] += timedelta(minutes=20)
    assert await clock.zone() == ZoneInfo("Asia/Kathmandu")
    assert calendar.asked == 2
    calendar.down, calendar.timezone = False, "Europe/Paris"
    now["at"] += timedelta(minutes=20)
    assert await clock.zone() == ZoneInfo("Europe/Paris")


async def test_the_daily_brief_is_due_at_that_time_on_the_owners_clock(clean_database) -> None:
    """08:00 for an owner in Kathmandu is 02:15 UTC: not 08:00 on the server's clock."""
    now = {"at": datetime(2027, 1, 11, 2, 10, tzinfo=UTC)}
    clock = OwnerClock(clean_database, CalendarIn("Asia/Kathmandu"), "UTC")  # type: ignore[arg-type]
    schedules = [Schedule("brief", "brief.daily", daily_at=time(8, 0))]
    scheduler = Scheduler(clean_database, schedules, clock.zone, clock=lambda: now["at"])
    assert await scheduler.tick() == []  # 07:55 in Kathmandu
    now["at"] += timedelta(minutes=10)
    assert await scheduler.tick() == ["brief"]  # 08:05 in Kathmandu
    now["at"] = datetime(2027, 1, 11, 8, 0, tzinfo=UTC)
    assert await scheduler.tick() == []  # the same day there: it has run
