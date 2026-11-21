"""meridian-calendar: the owner's Google Calendar, others' free/busy, and approved event changes."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from meridian.google.mime import check_address
from meridian.google.models import BusyInterval, ConflictError, Event, EventChanges, NewEvent, NotFoundError
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.common import (
    OUTWARD,
    OUTWARD_DESTRUCTIVE,
    READ_ONLY,
    GoogleSource,
    check_range,
    google_errors,
    parse_when,
    zone,
)
from meridian.mcp_servers.slots import Interval, SlotRules, free_slots, pick_spread


class EventsResult(BaseModel):
    timezone: str
    events: list[Event]


class EventWriteResult(BaseModel):
    status: Literal["created", "already_created", "updated", "cancelled", "already_cancelled"]
    timezone: str
    event: Event | None = None


class Slot(BaseModel):
    start: datetime
    end: datetime


class SlotsResult(BaseModel):
    timezone: str
    duration_minutes: int
    slots: list[Slot]
    checked: list[str]
    note: str = ""


class FreeBusyResult(BaseModel):
    timezone: str
    busy: dict[str, list[BusyInterval]]
    note: str = ""


def _local(dt: datetime, tz_name: str) -> datetime:
    return dt.astimezone(zone(tz_name))


MAX_EVENT = timedelta(hours=12)
MAX_GUESTS = 50


def _check_new_times(start: datetime, end: datetime, now: datetime) -> None:
    if end <= start:
        raise ToolError("The event must end after it starts.")
    if end - start > MAX_EVENT:
        raise ToolError("Events can be at most 12 hours long.")
    if start < now - timedelta(minutes=5):
        raise ToolError("That time is in the past. Check the date and the owner's timezone.")


def build_calendar_server(google: GoogleSource, approvals: ApprovalVerifier | None = None) -> MCPServer:
    approvals = approvals or ApprovalVerifier(None)
    server = MCPServer(
        "meridian-calendar",
        title="Google Calendar",
        instructions=(
            "Read the owner's calendar and, with the owner's approval, create, move or cancel events. Times "
            "are returned in the owner's timezone with an explicit offset; times without an offset are read "
            "in the owner's timezone."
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
    async def find_slots(
        start: str,
        end: str,
        duration_minutes: int = 30,
        attendees: list[str] | None = None,
        earliest: str = "09:00",
        latest: str = "17:30",
        include_weekends: bool = False,
        count: int = 3,
    ) -> SlotsResult:
        """Find free times for a meeting: use this instead of working out free time yourself.

        Checks the owner's calendar and, where shared, the attendees' busy times; keeps a 10-minute
        buffer around meetings; spreads the suggestions across days. start / end: the search window
        (ISO dates or datetimes in the owner's timezone, at most 14 days). earliest / latest: the part of
        the day to use, e.g. "13:00" and "17:30" for afternoons. Offer the slots to the owner, or book one
        with create_event.
        """
        if not 5 <= duration_minutes <= 480:
            raise ToolError("duration_minutes must be between 5 and 480.")
        try:
            day_start, day_end = time.fromisoformat(earliest), time.fromisoformat(latest)
        except ValueError as error:
            raise ToolError('earliest and latest must be times like "09:00".') from error
        if day_end <= day_start:
            raise ToolError("latest must be after earliest.")
        guests = [a.strip().lower() for a in (attendees or []) if a.strip()][:20]
        for guest in guests:
            check_address(guest)
        async with google_errors():
            client = await google()
            profile = await client.profile()
            tz = zone(profile.timezone)
            window_start, window_end = parse_when(start, tz), parse_when(end, tz, end=True)
            check_range(window_start, window_end, max_days=14)
            people = [profile.email, *[g for g in guests if g != profile.email.lower()]]
            busy_by_person = await client.freebusy(window_start, window_end, people)
        busy = [Interval(b.start, b.end) for blocks in busy_by_person.values() for b in blocks]
        rules = SlotRules(
            duration=timedelta(minutes=duration_minutes),
            day_start=day_start,
            day_end=day_end,
            weekdays_only=not include_weekends,
        )
        found = free_slots(
            busy, window=Interval(window_start, window_end), rules=rules, tz=tz, now=client.clock()
        )
        picked = pick_spread(found, max(1, min(count, 10)), tz)
        notes = [] if picked else ["No free time in that window; try a wider window or other hours."]
        if guests:
            notes.append("Attendees' busy times are only known if they share their calendar with the owner.")
        return SlotsResult(
            timezone=profile.timezone,
            duration_minutes=duration_minutes,
            slots=[
                Slot(start=_local(i.start, profile.timezone), end=_local(i.end, profile.timezone))
                for i in picked
            ],
            checked=people,
            note=" ".join(notes),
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

    @server.tool(annotations=READ_ONLY)
    async def get_event(event_id: str) -> EventsResult:
        """One event by id (from list_events)."""
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            event = await client.get_event(event_id)
        return EventsResult(
            timezone=tz,
            events=[
                event.model_copy(update={"start": _local(event.start, tz), "end": _local(event.end, tz)})
            ],
        )

    @server.tool(annotations=OUTWARD)
    async def create_event(
        title: str,
        start: str,
        end: str,
        attendees: list[str] | None = None,
        description: str = "",
        location: str = "",
        add_meet: bool = True,
        notify_guests: bool = True,
        approval_token: str = "",
    ) -> EventWriteResult:
        """Create an event on the owner's calendar and invite guests. Needs the owner's approval; calling it
        proposes the event.

        start / end: ISO 8601 datetimes, e.g. "2026-12-15T14:00" (read in the owner's timezone).
        attendees: exact email addresses of the guests (resolved beforehand; never guess one).
        add_meet: attach a Google Meet link.
        """
        approval = approvals.check(
            "calendar",
            "create_event",
            {
                "title": title,
                "start": start,
                "end": end,
                "attendees": attendees,
                "description": description,
                "location": location,
                "add_meet": add_meet,
                "notify_guests": notify_guests,
                "approval_token": approval_token,
            },
        )
        async with google_errors():
            guests = [check_address(a) for a in attendees or []]
            if len(guests) > MAX_GUESTS:
                raise ToolError(f"At most {MAX_GUESTS} guests per event.")
            client = await google()
            tz = (await client.profile()).timezone
            start_at, end_at = parse_when(start, zone(tz)), parse_when(end, zone(tz))
            _check_new_times(start_at, end_at, client.clock())
            new = NewEvent(
                id=approval.event_id,
                title=title,
                start=start_at,
                end=end_at,
                timezone=tz,
                attendees=guests,
                description=description,
                location=location,
                add_meet=add_meet,
            )
            try:
                event, status = await client.create_event(new, notify=notify_guests), "created"
            except ConflictError:
                event, status = await client.get_event(new.id), "already_created"
        return EventWriteResult(
            status=status,  # type: ignore[arg-type]
            timezone=tz,
            event=event.model_copy(update={"start": _local(event.start, tz), "end": _local(event.end, tz)}),
        )

    @server.tool(annotations=OUTWARD_DESTRUCTIVE)
    async def update_event(
        event_id: str,
        title: str = "",
        start: str = "",
        end: str = "",
        location: str = "",
        description: str = "",
        notify_guests: bool = True,
        approval_token: str = "",
    ) -> EventWriteResult:
        """Change an event: move it (start and end together), rename it, or change its location or
        description. Empty fields stay as they are. Guests are told about the change. Needs the owner's
        approval; calling it proposes the change.
        """
        approval_args = {
            "event_id": event_id,
            "title": title,
            "start": start,
            "end": end,
            "location": location,
            "description": description,
            "notify_guests": notify_guests,
            "approval_token": approval_token,
        }
        approvals.check("calendar", "update_event", approval_args)
        if bool(start) != bool(end):
            raise ToolError("To move an event, give both start and end.")
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            changes = EventChanges(
                title=title or None,
                location=location or None,
                description=description or None,
                timezone=tz,
            )
            if start:
                changes.start, changes.end = parse_when(start, zone(tz)), parse_when(end, zone(tz))
                _check_new_times(changes.start, changes.end, client.clock())
            event = await client.update_event(event_id, changes, notify=notify_guests)
        return EventWriteResult(
            status="updated",
            timezone=tz,
            event=event.model_copy(update={"start": _local(event.start, tz), "end": _local(event.end, tz)}),
        )

    @server.tool(annotations=OUTWARD_DESTRUCTIVE)
    async def cancel_event(
        event_id: str, notify_guests: bool = True, approval_token: str = ""
    ) -> EventWriteResult:
        """Cancel an event; guests are told unless notify_guests is false. Needs the owner's approval;
        calling it proposes the cancellation."""
        approvals.check(
            "calendar",
            "cancel_event",
            {"event_id": event_id, "notify_guests": notify_guests, "approval_token": approval_token},
        )
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            try:
                await client.cancel_event(event_id, notify=notify_guests)
            except NotFoundError:
                return EventWriteResult(status="already_cancelled", timezone=tz)
        return EventWriteResult(status="cancelled", timezone=tz)

    return server
