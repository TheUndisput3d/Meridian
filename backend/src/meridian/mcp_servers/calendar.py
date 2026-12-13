"""meridian-calendar: the owner's Google Calendar, others' free/busy, and approved event changes."""

from __future__ import annotations

from dataclasses import replace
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
    LocalTime,
    LocalTimeOrBlank,
    LocalWhen,
    check_range,
    google_errors,
    parse_when,
    zone,
)
from meridian.mcp_servers.slots import Interval, SlotRules, free_slots, pick_nearest, pick_spread


class EventsResult(BaseModel):
    timezone: str
    events: list[DatedEvent]
    # Set when no event in the range has the words that were asked for.
    note: str = ""
    # Events with those words that come after the range.
    later: list[DatedEvent] = []


class EventWriteResult(BaseModel):
    status: Literal["created", "already_created", "updated", "cancelled", "already_cancelled"]
    timezone: str
    event: Event | None = None


# The hours find_slots searches when it is given none, and looks around in when the hours it was
# given have nothing free.
WORKING_DAY = (time(9, 0), time(17, 30))


class Slot(BaseModel):
    day: str  # "Tuesday 15 December": the weekday is read, not worked out from the date
    start: datetime
    end: datetime


class DatedEvent(Event):
    day: str = ""  # the weekday and date it starts on, as for a slot


def day_name(when: datetime) -> str:
    return f"{when:%A} {when.day} {when:%B}"


class Clock(BaseModel):
    timezone: str
    now: datetime


class SlotsResult(BaseModel):
    timezone: str
    duration_minutes: int
    slots: list[Slot]
    # When nothing is free in the hours asked for: the nearest free times on the same days.
    outside_hours: list[Slot] = []
    checked: list[str]
    note: str = ""


class FreeBusyResult(BaseModel):
    timezone: str
    busy: dict[str, list[BusyInterval]]
    note: str = ""


def _local(dt: datetime, tz_name: str) -> datetime:
    return dt.astimezone(zone(tz_name))


def dated(events: list[Event], tz_name: str) -> list[DatedEvent]:
    """Events on the owner's clock, each with the day it starts on."""
    return [
        DatedEvent(
            **e.model_dump(exclude={"start", "end"}),
            start=_local(e.start, tz_name),
            end=_local(e.end, tz_name),
            day=day_name(_local(e.start, tz_name)),
        )
        for e in events
    ]


MAX_EVENT = timedelta(hours=12)
MAX_GUESTS = 50
# How far past the asked range list_events looks for the words it did not find there.
LOOK_AHEAD = timedelta(days=180)
LATER_EVENTS = 3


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
    async def clock() -> Clock:
        """The owner's timezone (the one their Google Calendar is set to) and the time there now.
        Every time these tools take or return is on this clock."""
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
        return Clock(timezone=tz, now=client.clock().astimezone(zone(tz)).replace(microsecond=0))

    @server.tool(annotations=READ_ONLY)
    async def list_events(start: LocalWhen, end: LocalWhen, query: str = "") -> EventsResult:
        """List the owner's events that overlap a time range, earliest first.

        start/end: ISO 8601 dates or datetimes, e.g. start="2026-12-10", end="2026-12-10" for one whole
        day, or "2026-12-10T09:00". An end date includes that whole day. At most 62 days.
        query: leave it out to see everything in the range (what is on a day, any meetings). Give it
        only to pick out events by words in their title, description or attendee emails. If no event
        has those words, you get everything in the range instead, with a note saying so, and under
        "later" the next events after the range that do have them.
        """
        note = ""
        later: list[Event] = []
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            start_at, end_at = parse_when(start, zone(tz)), parse_when(end, zone(tz), end=True)
            check_range(start_at, end_at, max_days=62)
            events = await client.list_events(start_at, end_at, query)
            if query.strip() and not events:
                # "Nothing matches these words" must not read as "nothing is on": a model that
                # filtered an afternoon by the word "meeting" was told so in a note and still
                # answered that the afternoon was free. So it gets what is on.
                events = await client.list_events(start_at, end_at, "")
                note = f"No event in this range has {query.strip()!r} in its title, description or attendees."
                if events:
                    note += (
                        f" So this is everything in the range ({len(events)} event"
                        f"{'s' if len(events) != 1 else ''}), whatever it is called."
                    )
                else:
                    note += " The range holds no events at all."
                # "When is my dentist appointment?" is asked without knowing the day. Whatever
                # range was guessed, the answer is the next event with that word.
                ahead = await client.list_events(end_at, end_at + LOOK_AHEAD, query)
                later = ahead[:LATER_EVENTS]
                if later:
                    note += (
                        f" After the range, {len(later)} event{'s' if len(later) != 1 else ''} with "
                        'those words: see "later".'
                    )

        return EventsResult(timezone=tz, note=note, events=dated(events, tz), later=dated(later, tz))

    @server.tool(annotations=READ_ONLY)
    async def find_slots(
        attendees: list[str],
        duration_minutes: int,
        start: LocalWhen,
        end: LocalWhen,
        earliest: str = "09:00",
        latest: str = "17:30",
        include_weekends: bool = False,
        count: int = 3,
    ) -> SlotsResult:
        """Find free times for an event, when the owner leaves the choice of time to you ("sometime next
        week", "Friday morning", "an afternoon"): a meeting with others, or time for the owner alone
        (focus time). It reads the calendar itself and returns times that are free, so there is no
        need to list the events and look for a gap. When the owner names the time, don't search:
        create the event at that time.

        attendees: the email address of everyone else the meeting is with, so that their busy times
        are avoided too (look a name up with the contacts tools first); [] when it is only for the
        owner. duration_minutes: how long the meeting is, e.g. 60 for an hour. start / end: the first
        and the last day to search (at most 14 days). For one day, both are that day: "next
        Tuesday" is start = end = that Tuesday's date. earliest / latest: the part of the day to
        search in, not the start and end of the event: "09:00" and "12:00" for a morning, "13:00"
        and "17:30" for an afternoon. A 10-minute buffer is kept around other meetings, and the
        suggestions are spread across days. When nothing is free in those hours, outside_hours has
        the nearest free times on the same days. Saturdays and Sundays are skipped unless
        include_weekends is true. The result is a list of suggestions and books nothing. Use
        create_event only when the owner asked for a meeting to be booked; when the times are to be
        offered to someone (in an email), they are for the reply or for the mail agent.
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
        window = Interval(window_start, window_end)

        def search(wanted: SlotRules) -> tuple[list[Interval], bool]:
            """The free slots, and whether they are back to back with another meeting. The gap
            around meetings is a preference: a free hour that starts right as another meeting ends
            is still free, and "no time" would be untrue."""
            spaced = free_slots(busy, window=window, rules=wanted, tz=tz, now=client.clock())
            if spaced:
                return spaced, False
            tight = replace(wanted, buffer=timedelta(0))
            return free_slots(busy, window=window, rules=tight, tz=tz, now=client.clock()), True

        def as_slot(found: Interval) -> Slot:
            begins = _local(found.start, profile.timezone)
            return Slot(day=day_name(begins), start=begins, end=_local(found.end, profile.timezone))

        notes = []
        found, back_to_back = search(rules)
        if found and back_to_back:
            notes.append("These times are back to back with another meeting (no 10-minute gap).")
        picked = pick_spread(found, max(1, min(count, 10)), tz)
        nearest: list[Interval] = []
        if not picked:
            # The window's end is exclusive: a window ending at midnight does not reach into that day.
            first = window_start.astimezone(tz).date()
            last = (window_end - timedelta(microseconds=1)).astimezone(tz).date()
            days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
            if not include_weekends and days and all(d.weekday() >= 5 for d in days):
                notes.append(
                    "Nothing was checked: the window is a weekend and include_weekends is false. This does "
                    "not mean the owner is busy. Search again with include_weekends=true, or create the "
                    "event at the time the owner named."
                )
            else:
                # "Nothing free, try other hours" left the next step to the model, and it asked the
                # owner. The finder knows what is free next to the hours it was given.
                whole_day = replace(
                    rules, day_start=min(day_start, WORKING_DAY[0]), day_end=max(day_end, WORKING_DAY[1])
                )
                nearest = pick_nearest(search(whole_day)[0], day_start, day_end, max(1, min(count, 10)), tz)
                notes.append(
                    f"No free {duration_minutes}-minute time between {earliest} and {latest} in that window."
                    + (
                        " outside_hours has the nearest free times on the same days: they start or end "
                        "outside those hours."
                        if nearest
                        else " Those days have no free time of that length at all: try other days."
                    )
                )
        if guests:
            notes.append("Attendees' busy times are only known if they share their calendar with the owner.")
        return SlotsResult(
            timezone=profile.timezone,
            duration_minutes=duration_minutes,
            slots=[as_slot(i) for i in picked],
            outside_hours=[as_slot(i) for i in nearest],
            checked=people,
            note=" ".join(notes),
        )

    @server.tool(annotations=READ_ONLY)
    async def freebusy(emails: list[str], start: LocalWhen, end: LocalWhen) -> FreeBusyResult:
        """When people are busy between start and end. Include the owner's own email to see theirs.

        Other people's calendars only show busy blocks, and only if they share free/busy with the owner;
        an empty list can mean "free" or "not shared". Whether such a person is free is learnt by
        asking them. At most 14 days.
        """
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            start_at, end_at = parse_when(start, zone(tz)), parse_when(end, zone(tz), end=True)
            check_range(start_at, end_at, max_days=14)
            owner = (await client.profile()).email.lower()
            busy = await client.freebusy(start_at, end_at, emails[:20])
        unknown = sorted(email for email, blocks in busy.items() if not blocks and email.lower() != owner)
        local = {
            email: [BusyInterval(start=_local(b.start, tz), end=_local(b.end, tz)) for b in blocks]
            for email, blocks in busy.items()
        }
        return FreeBusyResult(
            timezone=tz,
            busy=local,
            # "May mean it isn't shared" left the model to work out what follows, and it asked the
            # owner whether to ask the person, which is what the owner had asked for.
            note=(
                f"No busy times came back for {', '.join(unknown)}. That does not say they are free: "
                "people outside the owner's organisation rarely share their calendar. Whether they are "
                "free is theirs to say, so it is learnt by asking them."
                if unknown
                else ""
            ),
        )

    @server.tool(annotations=READ_ONLY)
    async def get_event(event_id: str) -> EventsResult:
        """One event by id (from list_events)."""
        async with google_errors():
            client = await google()
            tz = (await client.profile()).timezone
            event = await client.get_event(event_id)
        return EventsResult(timezone=tz, events=dated([event], tz))

    @server.tool(annotations=OUTWARD)
    async def create_event(
        title: str,
        start: LocalTime,
        end: LocalTime,
        attendees: list[str],
        description: str = "",
        location: str = "",
        add_meet: bool = True,
        notify_guests: bool = True,
        approval_token: str = "",
    ) -> EventWriteResult:
        """Create one event at one fixed time on the owner's calendar and invite the guests. Needs the
        owner's approval; calling it proposes the event. It is for a meeting that is to be booked. It
        is not a way to offer someone a choice of times: that is an email. The owner's calendar is
        looked at when the card is made, and the answer names anything already there at that time,
        so a time the owner named needs no search first.

        title: what the owner and the guests see in their calendars, so it names the person or the
        subject of the meeting.
        start / end: when it starts and ends on the owner's clock, e.g. "2026-12-15T14:00" for 2pm.
        attendees: the email address of everyone the meeting is with; [] when it is only for the
        owner. Look a name up with the contacts tools first; never guess an address, and don't
        leave a person out because you only have their name.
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
        start: LocalTimeOrBlank = "",
        end: LocalTimeOrBlank = "",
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
