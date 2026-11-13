"""meridian-calendar: read the owner's Google Calendar and others' free/busy."""

from __future__ import annotations

from datetime import datetime

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from meridian.google.models import BusyInterval, Event
from meridian.mcp_servers.common import READ_ONLY, GoogleSource, check_range, google_errors, parse_when, zone


class EventsResult(BaseModel):
    timezone: str
    events: list[Event]


class FreeBusyResult(BaseModel):
    timezone: str
    busy: dict[str, list[BusyInterval]]
    note: str = ""


def _local(dt: datetime, tz_name: str) -> datetime:
    return dt.astimezone(zone(tz_name))


def build_calendar_server(google: GoogleSource) -> MCPServer:
    server = MCPServer(
        "meridian-calendar",
        title="Google Calendar",
        instructions=(
            "Read the owner's calendar. Times are returned in the owner's timezone with an explicit offset. "
            "Dates without a time are interpreted in the owner's timezone."
        ),
    )

    @server.tool(annotations=READ_ONLY)
    async def list_events(start: str, end: str, query: str = "") -> EventsResult:
        """List the owner's events that overlap a time range, earliest first.

        start/end: ISO 8601 dates or datetimes, e.g. start="2026-12-10", end="2026-12-10" for one whole
        day, or "2026-12-10T09:00". An end date includes that whole day. At most 62 days.
        query: optional text to match in titles, descriptions or attendee emails.
        """
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            start_at, end_at = parse_when(start, zone(tz)), parse_when(end, zone(tz), end=True)
            check_range(start_at, end_at, max_days=62)
            events = await client.list_events(start_at, end_at, query)
        return EventsResult(
            timezone=tz,
            events=[
                e.model_copy(update={"start": _local(e.start, tz), "end": _local(e.end, tz)}) for e in events
            ],
        )

    @server.tool(annotations=READ_ONLY)
    async def freebusy(emails: list[str], start: str, end: str) -> FreeBusyResult:
        """When people are busy between start and end. Include the owner's own email to see theirs.

        Other people's calendars only show busy blocks, and only if they share free/busy with the owner;
        an empty list can mean "free" or "not shared". At most 14 days.
        """
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            start_at, end_at = parse_when(start, zone(tz)), parse_when(end, zone(tz), end=True)
            check_range(start_at, end_at, max_days=14)
            busy = await client.freebusy(start_at, end_at, emails[:20])
        local = {
            email: [BusyInterval(start=_local(b.start, tz), end=_local(b.end, tz)) for b in blocks]
            for email, blocks in busy.items()
        }
        return FreeBusyResult(
            timezone=tz,
            busy=local,
            note="An empty list for someone outside the owner's organisation may mean it isn't shared.",
        )

    return server
