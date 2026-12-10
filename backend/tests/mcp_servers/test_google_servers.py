"""Contract tests for the Google MCP servers, over the SDK's in-memory transport."""

import re
from datetime import datetime
from typing import Any

import pytest
from mcp.client.client import Client

from meridian.google.models import Message, Person
from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.contacts import build_contacts_server
from meridian.mcp_servers.gmail import build_gmail_server, reply_recipients
from meridian.mcp_servers.tasks import build_tasks_server

BUILDERS = {
    "gmail": build_gmail_server,
    "calendar": build_calendar_server,
    "contacts": build_contacts_server,
    "tasks": build_tasks_server,
}


async def call(server, tool: str, args: dict[str, Any]):
    async with Client(server) as client:
        return await client.call_tool(tool, args)


# Each tool's approval class, as its annotations declare it. Changing one is a security decision.
EXPECTED_CLASSES = {
    "gmail": {"search_messages": "read", "get_thread": "read", "send_email": "outward"},
    "calendar": {
        "clock": "read",
        "list_events": "read",
        "freebusy": "read",
        "get_event": "read",
        "find_slots": "read",
        "create_event": "outward",
        "update_event": "outward_destructive",
        "cancel_event": "outward_destructive",
    },
    "contacts": {"search_contacts": "read", "resolve_person": "read"},
    "tasks": {
        "list_task_lists": "read",
        "list_tasks": "read",
        "create_task": "private",
        "complete_task": "private",
        "delete_task": "private_destructive",
    },
}


def approval_class(a) -> str:
    if a.read_only_hint:
        assert a.open_world_hint is False
        return "read"
    if not a.open_world_hint:
        return "private_destructive" if a.destructive_hint else "private"
    return "outward_destructive" if a.destructive_hint else "outward"


@pytest.mark.parametrize("name", BUILDERS)
async def test_every_tool_is_classified_documented_and_typed(name, source) -> None:
    async with Client(BUILDERS[name](source)) as client:
        tools = (await client.list_tools()).tools
    assert {t.name: approval_class(t.annotations) for t in tools} == EXPECTED_CLASSES[name]
    for tool in tools:
        assert tool.description, tool.name
        assert len(tool.description) > 30, tool.name
        assert tool.output_schema is not None, tool.name
        needs_approval = approval_class(tool.annotations) not in ("read", "private")
        assert ("approval_token" in tool.input_schema["properties"]) is needs_approval, tool.name


@pytest.mark.parametrize(
    ("name", "tool", "args"),
    [
        ("gmail", "search_messages", {"query": "x"}),
        ("calendar", "list_events", {"start": "2026-12-09", "end": "2026-12-09"}),
        ("contacts", "search_contacts", {"query": "dana"}),
        ("tasks", "list_tasks", {}),
    ],
)
async def test_expired_google_access_tells_the_agent_to_ask_for_a_reconnect(
    name, tool, args, expired_source
) -> None:
    result = await call(BUILDERS[name](expired_source), tool, args)
    assert result.is_error
    assert "reconnect Google" in result.content[0].text


# --------------------------------------------------------------------------- gmail


async def test_search_messages_returns_structured_summaries(source) -> None:
    result = await call(build_gmail_server(source), "search_messages", {"query": "from:dana is:unread"})
    assert not result.is_error
    messages = result.structured_content["messages"]
    assert [m["id"] for m in messages] == ["m01"]
    assert messages[0]["sender"] == {"name": "Dana Whitfield", "email": "dana@acme.example"}
    assert "body" not in messages[0]


async def test_search_messages_shows_what_the_sender_alone_matches(source) -> None:
    """An over-specified query (a model's guess at the subject) must not read as "Dana never wrote"."""
    result = await call(
        build_gmail_server(source), "search_messages", {"query": "from:dana subject:zzz newer_than:1d"}
    )
    data = result.structured_content
    assert "m01" in [m["id"] for m in data["messages"]]
    assert "Nothing matched all of 'from:dana subject:zzz newer_than:1d'" in data["note"]
    assert "'from:dana' alone" in data["note"]


async def test_search_messages_explains_empty_results(source) -> None:
    result = await call(build_gmail_server(source), "search_messages", {"query": "from:nobody"})
    assert result.structured_content["messages"] == []
    assert "Try fewer words" in result.structured_content["note"]


async def test_get_thread_and_missing_thread(source) -> None:
    server = build_gmail_server(source)
    thread = (await call(server, "get_thread", {"thread_id": "t06"})).structured_content
    assert [m["id"] for m in thread["messages"]] == ["m06", "m07", "m08"]
    missing = await call(server, "get_thread", {"thread_id": "nope"})
    assert missing.is_error
    assert "not found" in missing.content[0].text


# --------------------------------------------------------------------------- calendar


async def test_the_calendar_says_which_clock_it_works_on(source) -> None:
    data = (await call(build_calendar_server(source), "clock", {})).structured_content
    assert data["timezone"] == "Europe/London"
    assert datetime.fromisoformat(data["now"]).tzinfo is not None


async def test_list_events_for_a_day_in_the_owner_timezone(source) -> None:
    result = await call(
        build_calendar_server(source), "list_events", {"start": "2026-12-09", "end": "2026-12-09"}
    )
    data = result.structured_content
    assert data["timezone"] == "Europe/London"
    assert [e["title"] for e in data["events"]] == ["Team standup", "Design review"]
    assert data["events"][1]["start"] == "2026-12-09T14:00:00Z"  # London is UTC+0 in December


async def test_list_events_rejects_bad_dates_and_huge_ranges(source) -> None:
    server = build_calendar_server(source)
    bad = await call(server, "list_events", {"start": "next tuesday", "end": "2026-12-10"})
    assert bad.is_error
    assert "ISO 8601" in bad.content[0].text
    huge = await call(server, "list_events", {"start": "2026-01-01", "end": "2026-12-31"})
    assert "too long" in huge.content[0].text
    backwards = await call(server, "list_events", {"start": "2026-12-10", "end": "2026-12-09T00:00"})
    assert "after the start" in backwards.content[0].text


async def test_freebusy(source) -> None:
    result = await call(
        build_calendar_server(source),
        "freebusy",
        {"emails": ["alex@example.com", "sam@northwind.example"], "start": "2026-12-16", "end": "2026-12-16"},
    )
    busy = result.structured_content["busy"]
    assert len(busy["alex@example.com"]) == 1
    assert busy["sam@northwind.example"] == [{"start": "2026-12-16T13:00:00Z", "end": "2026-12-16T15:00:00Z"}]


async def test_freebusy_says_what_an_empty_answer_means(source) -> None:
    """Sam Ortiz shares no calendar. "May mean it isn't shared" left the model asking the owner
    whether to ask Sam, which the owner had asked for."""
    server = build_calendar_server(source)
    week = {"start": "2026-12-14", "end": "2026-12-20"}
    data = (await call(server, "freebusy", {"emails": ["sam.ortiz@mail.example"], **week})).structured_content
    assert data["busy"] == {"sam.ortiz@mail.example": []}
    assert data["note"].startswith("No busy times came back for sam.ortiz@mail.example.")
    assert "learnt by asking them" in data["note"]
    # The owner's own empty week is simply free.
    own = (
        await call(
            server, "freebusy", {"emails": ["alex@example.com"], "start": "2026-12-19", "end": "2026-12-19"}
        )
    ).structured_content
    assert own["note"] == ""


# --------------------------------------------------------------------------- contacts


async def test_resolve_person_flags_two_danas_as_ambiguous(source) -> None:
    data = (await call(build_contacts_server(source), "resolve_person", {"name": "Dana"})).structured_content
    assert data["ambiguous"] is True
    assert {c["email"] for c in data["candidates"]} == {"dana@acme.example", "dana.okafor@mail.example"}
    assert "ask them" in data["advice"]


async def test_resolve_person_shows_the_last_email_exchanged_with_each_match(source) -> None:
    """ "Reply to Dana's email about the renewal": two Danas, and only one wrote about a renewal."""
    data = (await call(build_contacts_server(source), "resolve_person", {"name": "Dana"})).structured_content
    last = {c["email"]: c.get("last_email", "") for c in data["candidates"]}
    assert "renewal" in last["dana@acme.example"].lower()
    assert "renewal" not in last["dana.okafor@mail.example"].lower()
    assert "last_email is the subject of the newest email" in data["advice"]


async def test_resolve_person_tells_two_danas_apart_by_what_their_email_is_about(source) -> None:
    server = build_contacts_server(source)
    for hint in ("renewal", "renewal email", "Acme contract"):
        one = (await call(server, "resolve_person", {"name": "Dana", "hint": hint})).structured_content
        assert [c["email"] for c in one["candidates"]] == ["dana@acme.example"], hint
        assert one["ambiguous"] is False
    # Words that fit different people single out neither.
    mixed = (
        await call(server, "resolve_person", {"name": "Dana", "hint": "renewal Okafor"})
    ).structured_content
    assert mixed["ambiguous"] is True
    # A hint that fits nobody narrows nothing: both are still there, and it is still ambiguous.
    both = (await call(server, "resolve_person", {"name": "Dana", "hint": "wedding"})).structured_content
    assert both["ambiguous"] is True
    assert len(both["candidates"]) == 2


async def test_resolve_person_takes_a_written_address_as_it_is(source) -> None:
    """The owner wrote the address out: there is nothing to resolve, whoever else shares the name."""
    server = build_contacts_server(source)
    known = (await call(server, "resolve_person", {"name": "dana.okafor@mail.example"})).structured_content
    assert known["ambiguous"] is False
    assert [(c["name"], c["email"]) for c in known["candidates"]] == [
        ("Dana Okafor", "dana.okafor@mail.example")
    ]
    assert "already an email address" in known["advice"]
    new = (await call(server, "resolve_person", {"name": "someone.new@mail.example"})).structured_content
    assert [(c["email"], c["source"]) for c in new["candidates"]] == [("someone.new@mail.example", "given")]
    broken = await call(server, "resolve_person", {"name": "zed@@nowhere"})
    assert broken.is_error
    assert "not a valid one" in broken.content[0].text


async def test_resolve_person_takes_an_exact_full_name_as_one_person(source) -> None:
    data = (
        await call(build_contacts_server(source), "resolve_person", {"name": "Dana Okafor"})
    ).structured_content
    assert data["ambiguous"] is False
    assert [c["email"] for c in data["candidates"]] == ["dana.okafor@mail.example"]


async def test_resolve_person_uses_a_hint_and_recent_mail(source) -> None:
    data = (
        await call(build_contacts_server(source), "resolve_person", {"name": "Dana", "hint": "acme"})
    ).structured_content
    assert data["ambiguous"] is False
    assert data["candidates"][0]["email"] == "dana@acme.example"
    assert data["candidates"][0]["last_emailed"] is not None


async def test_resolve_person_finds_correspondents_who_are_not_contacts(source) -> None:
    data = (
        await call(build_contacts_server(source), "resolve_person", {"name": "Weekly"})
    ).structured_content
    assert data["candidates"][0] | {"last_emailed": None} == {
        "name": "Weekly AI Digest",
        "email": "digest@weekly-ai.example",
        "organization": "",
        "source": "mail",
        "last_emailed": None,
        "last_email": "This week in AI agents",
    }


async def test_resolve_person_with_no_match(source) -> None:
    data = (await call(build_contacts_server(source), "resolve_person", {"name": "Zelda"})).structured_content
    assert data["candidates"] == []
    assert "Ask the owner for the person's email" in data["advice"]


# --------------------------------------------------------------------------- tasks


async def test_tasks(source) -> None:
    server = build_tasks_server(source)
    lists = (await call(server, "list_task_lists", {})).structured_content["task_lists"]
    assert [tl["id"] for tl in lists] == ["tl-main", "tl-home"]
    tasks = (await call(server, "list_tasks", {"list_id": "tl-main"})).structured_content["tasks"]
    assert tasks[0]["title"] == "Send contract feedback to Dana"
    assert tasks[0]["due"] == "2026-12-11"


async def test_list_tasks_filters_by_due_window(source) -> None:
    server = build_tasks_server(source)
    week = (
        await call(server, "list_tasks", {"due_after": "2026-12-07", "due_before": "2026-12-13"})
    ).structured_content["tasks"]
    assert [t["title"] for t in week] == ["Send contract feedback to Dana"]
    bad = await call(server, "list_tasks", {"due_before": "Friday"})
    assert bad.is_error
    assert "ISO dates" in bad.content[0].text


# A half-hour for the owner alone: who it is with and how long it is are always given.
ALONE = {"attendees": [], "duration_minutes": 30}


async def test_find_slots_has_to_be_told_who_and_how_long(source) -> None:
    """Left optional, a small model left them out: it searched for the default half-hour without
    the other person, and booked that when an hour with Sam was asked for."""
    async with Client(build_calendar_server(source)) as client:
        tools = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
    assert list(tools["find_slots"]["properties"])[:4] == ["attendees", "duration_minutes", "start", "end"]
    assert tools["find_slots"]["required"] == ["attendees", "duration_minutes", "start", "end"]
    assert tools["create_event"]["required"] == ["title", "start", "end", "attendees"]


async def test_find_slots_offers_back_to_back_times_before_it_says_there_are_none(source) -> None:
    """Thursday the 17th: Sam is busy 14:00-15:00 and the owner from 16:00. With a 10-minute gap
    around every meeting no hour fits, yet 13:00-14:00 is free for both."""
    result = await call(
        build_calendar_server(source),
        "find_slots",
        {
            "attendees": ["sam@northwind.example"],
            "duration_minutes": 60,
            "start": "2026-12-17",
            "end": "2026-12-17",
            "earliest": "13:00",
            "latest": "17:30",
        },
    )
    data = result.structured_content
    assert [s["start"][:16] for s in data["slots"]] == ["2026-12-17T13:00", "2026-12-17T15:00"]
    assert "back to back" in data["note"]


async def test_find_slots_gives_the_nearest_free_time_when_the_hours_asked_for_are_taken(source) -> None:
    """ "Two hours of focus time on Friday morning", searched as 09:00 to 11:00: the standup at 09:30
    is in the way. Told only that nothing was free, the model asked the owner what to do; 10:00 to
    12:00 was free all along."""
    server = build_calendar_server(source)
    friday = {"attendees": [], "duration_minutes": 120, "start": "2026-12-11", "end": "2026-12-11"}
    data = (
        await call(server, "find_slots", friday | {"earliest": "09:00", "latest": "11:00"})
    ).structured_content
    assert data["slots"] == []
    assert [(s["day"], s["start"][11:16], s["end"][11:16]) for s in data["outside_hours"]] == [
        ("Friday 11 December", "10:00", "12:00")
    ]
    assert "outside_hours has the nearest free times on the same days" in data["note"]
    # With room in the hours asked for, nothing else is offered.
    data = (
        await call(server, "find_slots", friday | {"earliest": "09:00", "latest": "12:00"})
    ).structured_content
    assert [s["start"][11:16] for s in data["slots"]] == ["10:00"]
    assert data["outside_hours"] == []


async def test_find_slots_avoids_everyone_s_busy_time(source) -> None:
    data = (
        await call(
            build_calendar_server(source),
            "find_slots",
            {
                "attendees": ["sam@northwind.example"],
                "duration_minutes": 30,
                "start": "2026-12-16",
                "end": "2026-12-16",
                "earliest": "13:00",
                "count": 5,
            },
        )
    ).structured_content
    assert data["checked"] == ["alex@example.com", "sam@northwind.example"]
    starts = [s["start"] for s in data["slots"]]
    assert starts
    assert all(s >= "2026-12-16T15:30" for s in starts)
    assert "share their calendar" in data["note"]


async def test_find_slots_never_offers_the_past_or_weekends(source) -> None:
    data = (
        await call(
            build_calendar_server(source), "find_slots", ALONE | {"start": "2026-12-09", "end": "2026-12-14"}
        )
    ).structured_content
    days = {s["start"][:10] for s in data["slots"]}
    assert "2026-12-12" not in days
    assert "2026-12-13" not in days
    assert all(s["start"] >= "2026-12-09T09:00" for s in data["slots"])


async def test_list_events_says_when_only_the_word_filter_came_up_empty(source) -> None:
    """A model that adds query="meeting" must not conclude the afternoon is free."""
    server = build_calendar_server(source)
    day = {"start": "2026-12-09", "end": "2026-12-09"}
    everything = (await call(server, "list_events", day)).structured_content
    assert everything["events"]
    assert everything["note"] == ""
    # It is told so in the note, and it gets what is on: a note alone was read past.
    filtered = (await call(server, "list_events", day | {"query": "zzz"})).structured_content
    assert filtered["events"] == everything["events"]
    assert "'zzz'" in filtered["note"]
    assert f"everything in the range ({len(everything['events'])} events)" in filtered["note"]
    empty = (
        await call(server, "list_events", {"start": "2027-03-06", "end": "2027-03-06", "query": "zzz"})
    ).structured_content
    assert empty["events"] == []
    assert "holds no events at all" in empty["note"]


async def test_find_slots_says_when_a_weekend_was_not_checked(source) -> None:
    """An empty result for a Sunday must not read as "the owner is busy": nothing was looked at."""
    server = build_calendar_server(source)
    window = ALONE | {"start": "2026-12-13", "end": "2026-12-13", "earliest": "17:00", "latest": "18:00"}
    skipped = (await call(server, "find_slots", window)).structured_content
    assert skipped["slots"] == []
    assert "Nothing was checked" in skipped["note"]
    assert "include_weekends=true" in skipped["note"]
    included = (await call(server, "find_slots", window | {"include_weekends": True})).structured_content
    assert [s["start"][:16] for s in included["slots"]] == ["2026-12-13T17:00", "2026-12-13T17:30"]
    assert included["note"] == ""


@pytest.mark.parametrize(
    "args",
    [
        {"duration_minutes": 0},
        {"earliest": "18:00", "latest": "09:00"},
        {"earliest": "noon"},
        {"attendees": ["not an address"]},
    ],
)
async def test_find_slots_rejects_bad_input(source, args) -> None:
    result = await call(
        build_calendar_server(source),
        "find_slots",
        ALONE | {"start": "2026-12-16", "end": "2026-12-17"} | args,
    )
    assert result.is_error


async def test_search_contacts_matches_plain_words_and_says_when_nothing_does(source) -> None:
    server = build_contacts_server(source)
    plain = (await call(server, "search_contacts", {"query": "dana"})).structured_content
    assert plain["contacts"]
    assert plain["note"] == ""
    # A model that means "starts with dana" writes a wildcard. No name contains a star.
    starred = (await call(server, "search_contacts", {"query": "dana*"})).structured_content
    assert starred["contacts"] == plain["contacts"]
    nobody = (await call(server, "search_contacts", {"query": "zzz*"})).structured_content
    assert nobody["contacts"] == []
    assert "matches 'zzz'" in nobody["note"]


async def test_calendar_times_are_declared_as_the_owners_clock_without_an_offset(source) -> None:
    """A model that adds "Z" out of habit moves an event by the owner's distance from UTC. The
    schema says wall-clock time; a grammar-constrained model is held to it."""
    async with Client(build_calendar_server(source)) as client:
        tools = {tool.name: tool.input_schema["properties"] for tool in (await client.list_tools()).tools}
    start = tools["create_event"]["start"]
    assert "no offset" in start["description"]
    assert re.fullmatch(start["pattern"], "2026-12-15T14:00")
    assert re.fullmatch(start["pattern"], "2026-12-15T14:00:00")
    for moved in ("2026-12-15T14:00Z", "2026-12-15T14:00:00+00:00", "2026-12-15"):
        assert not re.fullmatch(start["pattern"], moved)
    # A range can be whole days; a change can leave the time as it is.
    assert re.fullmatch(tools["list_events"]["end"]["pattern"], "2026-12-15")
    assert re.fullmatch(tools["update_event"]["start"]["pattern"], "")
    assert tools["update_event"]["start"]["default"] == ""


async def test_a_time_from_a_tool_result_is_still_accepted_with_its_offset(source) -> None:
    """Slots and events come back with an offset, and the slot picker and the follow-up workflow
    pass those values back unchanged, so the server reads an offset when one is there."""
    result = await call(
        build_calendar_server(source),
        "list_events",
        {"start": "2026-12-09T00:00:00+00:00", "end": "2026-12-09T23:59:00+00:00"},
    )
    assert not result.is_error
    assert result.structured_content["events"]


async def test_a_thread_says_who_a_reply_goes_to(source) -> None:
    """Dana wrote to the owner. Whoever answers must not have to tell "sender" from "to": a model
    that read the fields addressed the reply to the owner."""
    thread = (await call(build_gmail_server(source), "get_thread", {"thread_id": "t01"})).structured_content
    assert thread["reply_to"] == ["dana@acme.example"]
    assert all("rfc822_message_id" not in m or m["rfc822_message_id"] == "" for m in thread["messages"])


def test_a_reply_goes_to_the_last_person_who_is_not_the_owner() -> None:
    def message(sender: str, to: str) -> Message:
        return Message(
            id="m",
            thread_id="t",
            sender=Person(email=sender),
            to=[Person(email=to)],
            date=datetime(2026, 12, 9),
        )

    owner = "alex@example.com"
    theirs, mine = message("dana@acme.example", owner), message("Alex@Example.com", "dana@acme.example")
    assert reply_recipients([theirs], owner) == ["dana@acme.example"]
    assert reply_recipients([theirs, mine], owner) == ["dana@acme.example"]
    # The owner wrote first and nobody has answered: a follow-up goes to the same people.
    assert reply_recipients([mine], owner) == ["dana@acme.example"]
    assert reply_recipients([], owner) == []


async def test_send_email_asks_for_the_thread_before_the_recipients(source) -> None:
    """A model writes its arguments in the declared order. With the thread first, it has said "this
    is a reply" by the time it reaches ``to``."""
    async with Client(build_gmail_server(source)) as client:
        tools = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
    send = tools["send_email"]
    assert list(send["properties"])[:4] == ["reply_to_thread_id", "to", "subject", "body"]
    # Both are always written. Left optional, a model that writes only what it must left out the
    # thread and the recipients together, and no reply could be made at all.
    assert send["required"] == ["reply_to_thread_id", "to", "subject", "body"]


async def test_list_events_points_to_the_next_event_with_the_words(source) -> None:
    """ "When is my dentist appointment?" The model has to give a range and cannot know the right
    one. The appointment is on the 17th; a search of this week says where it is."""
    result = await call(
        build_calendar_server(source),
        "list_events",
        {"start": "2026-12-09", "end": "2026-12-13", "query": "dentist"},
    )
    data = result.structured_content
    assert [(e["title"], e["start"][:16]) for e in data["later"]] == [("Dentist", "2026-12-17T16:00")]
    assert 'After the range, 1 event with those words: see "later".' in data["note"]
    found = (
        await call(
            build_calendar_server(source),
            "list_events",
            {"start": "2026-12-14", "end": "2026-12-20", "query": "dentist"},
        )
    ).structured_content
    assert [e["title"] for e in found["events"]] == ["Dentist"]
    assert found["later"] == []


async def test_calendar_results_name_the_weekday(source) -> None:
    """Asked for Tuesday, a model searched Monday and Tuesday, took the first time offered and
    called it Tuesday: a date alone does not say which day it is."""
    server = build_calendar_server(source)
    slots = (
        await call(server, "find_slots", ALONE | {"start": "2026-12-14", "end": "2026-12-15", "count": 20})
    ).structured_content["slots"]
    assert {s["day"] for s in slots} == {"Monday 14 December", "Tuesday 15 December"}
    assert all(s["day"].startswith("Monday") == s["start"].startswith("2026-12-14") for s in slots)
    events = (
        await call(server, "list_events", {"start": "2026-12-17", "end": "2026-12-17"})
    ).structured_content["events"]
    assert events
    assert {e["day"] for e in events} == {"Thursday 17 December"}
