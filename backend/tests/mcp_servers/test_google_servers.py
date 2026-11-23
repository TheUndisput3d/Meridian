"""Contract tests for the Google MCP servers, over the SDK's in-memory transport."""

from typing import Any

import pytest
from mcp.client.client import Client

from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.contacts import build_contacts_server
from meridian.mcp_servers.gmail import build_gmail_server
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


# --------------------------------------------------------------------------- contacts


async def test_resolve_person_flags_two_danas_as_ambiguous(source) -> None:
    data = (await call(build_contacts_server(source), "resolve_person", {"name": "Dana"})).structured_content
    assert data["ambiguous"] is True
    assert {c["email"] for c in data["candidates"]} == {"dana@acme.example", "dana.okafor@mail.example"}
    assert "Ask the owner" in data["advice"]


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


async def test_find_slots_avoids_everyone_s_busy_time(source) -> None:
    data = (
        await call(
            build_calendar_server(source),
            "find_slots",
            {
                "start": "2026-12-16",
                "end": "2026-12-16",
                "attendees": ["sam@northwind.example"],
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
        await call(build_calendar_server(source), "find_slots", {"start": "2026-12-09", "end": "2026-12-14"})
    ).structured_content
    days = {s["start"][:10] for s in data["slots"]}
    assert "2026-12-12" not in days
    assert "2026-12-13" not in days
    assert all(s["start"] >= "2026-12-09T09:00" for s in data["slots"])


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
        build_calendar_server(source), "find_slots", {"start": "2026-12-16", "end": "2026-12-17"} | args
    )
    assert result.is_error
