from datetime import UTC, datetime, timedelta

import pytest

from meridian.google.fake import FakeGoogle
from meridian.google.fake.client import parse_query
from meridian.google.models import NotFoundError

# A Wednesday morning in London (winter, so UTC+0).
NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle(now=NOW)


def test_parse_query_supports_common_operators() -> None:
    q = parse_query('from:dana is:unread subject:"contract renewal" newer_than:7d label:inbox invoice')
    assert q.sender == ["dana"]
    assert q.unread is True
    assert q.subject == ["contract renewal"]
    assert q.newer_than == timedelta(days=7)
    assert q.labels == ["inbox"]
    assert q.terms == ["invoice"]


def test_parse_query_reads_or_as_alternatives() -> None:
    q = parse_query("from:dana subject:'renewal' OR 'extension' OR contract in:inbox")
    assert (q.sender, q.labels, q.terms, q.subject) == (["dana"], ["inbox"], [], [])
    [group] = q.any_of
    assert [(one.subject, one.terms) for one in group] == [
        (["renewal"], []),
        ([], ["extension"]),
        ([], ["contract"]),
    ]


async def test_search_matches_any_side_of_an_or_like_gmail(google: FakeGoogle) -> None:
    """A model's query: every extra word used to be required, so one that isn't in the mail hid it."""
    found = await google.search_messages("from:dana renewal OR extension OR zzz")
    assert "m01" in [m.id for m in found]
    assert await google.search_messages("from:dana zzz OR yyy") == []


async def test_profile(google: FakeGoogle) -> None:
    profile = await google.profile()
    assert (profile.email, profile.timezone) == ("alex@example.com", "Europe/London")


async def test_search_by_sender_and_unread(google: FakeGoogle) -> None:
    results = await google.search_messages("from:dana is:unread")
    assert [m.id for m in results] == ["m01"]
    assert results[0].date == datetime(2026, 12, 9, 8, 12, tzinfo=UTC)


async def test_search_is_newest_first_and_limited(google: FakeGoogle) -> None:
    results = await google.search_messages("in:inbox", max_results=3)
    assert len(results) == 3
    assert results == sorted(results, key=lambda m: m.date, reverse=True)


async def test_search_free_text_matches_body_and_newer_than(google: FakeGoogle) -> None:
    assert [m.id for m in await google.search_messages("tenancy")] == ["m04"]
    assert await google.search_messages("tenancy newer_than:2d") == []


async def test_summaries_do_not_include_bodies(google: FakeGoogle) -> None:
    summary = (await google.search_messages("from:sam"))[0]
    assert not hasattr(summary, "body")
    assert summary.snippet.startswith("Hey Alex")


async def test_get_thread_returns_messages_in_order(google: FakeGoogle) -> None:
    thread = await google.get_thread("t06")
    assert [m.id for m in thread.messages] == ["m06", "m07", "m08"]
    assert "Agenda attached" in thread.messages[-1].body
    with pytest.raises(NotFoundError):
        await google.get_thread("nope")


async def test_list_events_expands_weekday_repeats(google: FakeGoogle) -> None:
    start = datetime(2026, 12, 9, tzinfo=UTC)
    events = await google.list_events(start, start + timedelta(days=1))
    assert [e.title for e in events] == ["Team standup", "Design review"]
    assert events[1].meet_link
    weekend = await google.list_events(datetime(2026, 12, 12, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC))
    assert "Team standup" not in [e.title for e in weekend]


async def test_list_events_query(google: FakeGoogle) -> None:
    week = await google.list_events(NOW, NOW + timedelta(days=7), query="dana@acme")
    assert [e.title for e in week] == ["Acme contract call"]


async def test_freebusy_for_owner_and_others(google: FakeGoogle) -> None:
    start, end = NOW + timedelta(days=7), NOW + timedelta(days=8)
    busy = await google.freebusy(
        start, end, ["alex@example.com", "sam@northwind.example", "stranger@x.example"]
    )
    assert len(busy["alex@example.com"]) == 1  # standup
    assert busy["sam@northwind.example"][0].start == datetime(2026, 12, 16, 13, 0, tzinfo=UTC)
    assert busy["stranger@x.example"] == []


async def test_search_contacts_finds_both_danas_and_other_contacts(google: FakeGoogle) -> None:
    danas = await google.search_contacts("dana")
    assert [c.name for c in danas] == ["Dana Whitfield", "Dana Okafor"]
    sams = await google.search_contacts("sam")
    assert {(c.name, c.source) for c in sams} == {("Sam Patel", "contacts"), ("Sam Ortiz", "other_contacts")}
    assert [c.name for c in await google.search_contacts("acme lena")] == ["Lena Fischer"]


async def test_tasks_sorted_by_due_date(google: FakeGoogle) -> None:
    tasks = await google.list_tasks()
    assert [t.title for t in tasks][:2] == [
        "Send contract feedback to Dana",
        "Reply to Tom about the rent review",
    ]
    assert all(not t.completed for t in tasks)
    assert len(await google.list_tasks(include_completed=True)) == len(tasks) + 1
    assert [t.title for t in await google.list_tasks("tl-home")] == ["Fix the bike's back brake"]
    with pytest.raises(NotFoundError):
        await google.list_tasks("missing")
