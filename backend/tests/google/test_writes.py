"""Google writes: MIME building, FakeGoogle side effects, and the REST requests."""

import base64
import email
import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from meridian.google.fake import FakeGoogle
from meridian.google.mime import MAX_RECIPIENTS, InvalidMessage, build_mime, check_address
from meridian.google.models import (
    ConflictError,
    EventChanges,
    NewEvent,
    NewTask,
    NotFoundError,
    OutgoingMessage,
)
from meridian.google.rest import RestGoogle

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


def outgoing(**kw) -> OutgoingMessage:
    return OutgoingMessage(
        **{
            "message_id": "<p1@meridian.local>",
            "to": ["dana@acme.example"],
            "subject": "Late",
            "body": "10 min",
        }
        | kw
    )


# MIME -------------------------------------------------------------------------------------


def test_mime_has_our_message_id_and_reply_headers() -> None:
    mime = build_mime(
        outgoing(in_reply_to="<m01@fake.mail>", references="<m00@fake.mail>", cc=["sam@x.example"]),
        sender="alex@example.com",
        sender_name="Alex Morgan",
    )
    assert mime["Message-ID"] == "<p1@meridian.local>"
    assert mime["From"] == "Alex Morgan <alex@example.com>"
    assert mime["Cc"] == "sam@x.example"
    assert mime["In-Reply-To"] == "<m01@fake.mail>"
    assert mime["References"] == "<m00@fake.mail> <m01@fake.mail>"
    assert mime.get_content().strip() == "10 min"


@pytest.mark.parametrize(
    "bad",
    [
        {"to": ["not-an-email"]},
        {"to": ["dana@localhost"]},
        {"to": []},
        {"to": ["a@b.example\r\nBcc: evil@x.example"]},
        {"subject": "Hi\r\nBcc: evil@x.example"},
        {"to": [f"p{i}@x.example" for i in range(MAX_RECIPIENTS + 1)]},
    ],
)
def test_mime_refuses_bad_recipients_and_header_injection(bad) -> None:
    with pytest.raises(InvalidMessage):
        build_mime(outgoing(**bad), sender="alex@example.com")


# FakeGoogle -------------------------------------------------------------------------------


async def test_fake_send_is_findable_by_message_id_and_flags_duplicates() -> None:
    google = FakeGoogle(now=NOW)
    sent = await google.send_message(outgoing())
    assert (await google.find_sent("<p1@meridian.local>")) == sent
    assert await google.find_sent("<other@meridian.local>") is None
    assert next(m.id for m in await google.search_messages("in:sent to:dana")) == sent.id
    await google.send_message(outgoing())
    assert ("duplicate_send", {"message_id": "<p1@meridian.local>"}) in google.calls


async def test_fake_reply_stays_in_the_thread() -> None:
    google = FakeGoogle(now=NOW)
    sent = await google.send_message(outgoing(thread_id="t01", in_reply_to="<m01@fake.mail>"))
    assert sent.thread_id == "t01"
    assert (await google.get_thread("t01")).messages[-1].body == "10 min"


async def test_fake_events_create_conflict_update_cancel() -> None:
    google = FakeGoogle(now=NOW)
    start = NOW + timedelta(days=1)
    event = NewEvent(
        id="abc123",
        title="Sync",
        start=start,
        end=start + timedelta(minutes=30),
        timezone="Europe/London",
        attendees=["sam@x.example"],
    )
    created = await google.create_event(event)
    assert created.meet_link
    assert [a.email for a in created.attendees] == ["alex@example.com", "sam@x.example"]
    with pytest.raises(ConflictError):
        await google.create_event(event)
    moved = await google.update_event(
        "abc123", EventChanges(start=start + timedelta(hours=1), end=start + timedelta(hours=2))
    )
    assert moved.start == start + timedelta(hours=1)
    busy = await google.freebusy(start, start + timedelta(hours=3), ["alex@example.com"])
    assert any(b.start == moved.start for b in busy["alex@example.com"])
    await google.cancel_event("abc123")
    with pytest.raises(NotFoundError):
        await google.get_event("abc123")
    assert [c[0] for c in google.calls] == ["create_event", "create_event", "update_event", "cancel_event"]


async def test_fake_tasks_create_complete_delete() -> None:
    google = FakeGoogle(now=NOW)
    task = await google.create_task(NewTask(list_id="tl-main", title="Send contract", due=date(2026, 12, 11)))
    assert task in await google.list_tasks("tl-main")
    done = await google.set_task_completed("tl-main", task.id, True)
    assert done.completed
    assert done not in await google.list_tasks("tl-main")
    await google.delete_task("tl-main", task.id)
    with pytest.raises(NotFoundError):
        await google.set_task_completed("tl-main", task.id, False)
    with pytest.raises(NotFoundError):
        await google.create_task(NewTask(list_id="nope", title="x"))


# REST -------------------------------------------------------------------------------------


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.event_status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "alex@gmail.example"})
        if path.endswith("/settings/timezone"):
            return httpx.Response(200, json={"value": "Europe/London"})
        if path.endswith("/messages/send"):
            return httpx.Response(200, json={"id": "g1", "threadId": "gt1"})
        if path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g1", "threadId": "gt1"}]})
        if path.endswith("/calendars/primary/events") and request.method == "POST":
            if self.event_status == 409:
                return httpx.Response(
                    409, json={"error": {"message": "The requested identifier already exists."}}
                )
            body = json.loads(request.content)
            return httpx.Response(
                200, json={**body, "summary": body["summary"], "hangoutLink": "https://meet.google.com/x"}
            )
        if "/events/" in path and request.method == "DELETE":
            return httpx.Response(410, json={"error": {"message": "Resource has been deleted"}})
        if "/tasks" in path and request.method == "POST":
            return httpx.Response(200, json={"id": "k9", **json.loads(request.content)})
        return httpx.Response(404, json={"error": {"message": "nope"}})


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def rest(recorder) -> RestGoogle:
    async def token() -> str:
        return "tok"

    return RestGoogle(token, httpx.AsyncClient(transport=httpx.MockTransport(recorder)))


async def test_rest_send_posts_raw_mime_in_the_thread(rest, recorder) -> None:
    sent = await rest.send_message(outgoing(thread_id="gt0"))
    assert (sent.id, sent.thread_id) == ("g1", "gt1")
    send = next(r for r in recorder.requests if r.url.path.endswith("/messages/send"))
    body = json.loads(send.content)
    assert body["threadId"] == "gt0"
    parsed = email.message_from_bytes(base64.urlsafe_b64decode(body["raw"]))
    assert parsed["Message-ID"] == "<p1@meridian.local>"
    assert parsed["From"] == "alex@gmail.example"


async def test_rest_find_sent_searches_by_rfc822_id(rest, recorder) -> None:
    assert (await rest.find_sent("<p1@meridian.local>")).id == "g1"
    assert recorder.requests[-1].url.params["q"] == "in:sent rfc822msgid:p1@meridian.local"


async def test_rest_create_event_with_meet_and_conflict(rest, recorder) -> None:
    start = datetime(2026, 12, 10, 14, tzinfo=UTC)
    event = NewEvent(
        id="abc123",
        title="Sync",
        start=start,
        end=start + timedelta(minutes=30),
        timezone="Europe/London",
        attendees=["sam@x.example"],
    )
    created = await rest.create_event(event)
    assert created.meet_link == "https://meet.google.com/x"
    request = recorder.requests[-1]
    assert request.url.params["conferenceDataVersion"] == "1"
    assert request.url.params["sendUpdates"] == "all"
    body = json.loads(request.content)
    assert body["id"] == "abc123"
    assert body["conferenceData"]["createRequest"]["requestId"] == "abc123"
    recorder.event_status = 409
    with pytest.raises(ConflictError):
        await rest.create_event(event)


async def test_rest_cancel_of_deleted_event_is_not_found(rest) -> None:
    with pytest.raises(NotFoundError):
        await rest.cancel_event("gone", notify=False)


async def test_rest_create_task_sends_rfc3339_due(rest, recorder) -> None:
    task = await rest.create_task(NewTask(list_id="L1", title="Send contract", due=date(2026, 12, 11)))
    assert task.due == date(2026, 12, 11)
    assert json.loads(recorder.requests[-1].content)["due"] == "2026-12-11T00:00:00.000Z"


@pytest.mark.parametrize(
    "address", ["zed@@nowhere", "rita 918@mail.example", "rita@918@mail.example", "a@b", "", "@x.com", "maya"]
)
def test_malformed_addresses_are_invalid_not_a_crash(address: str) -> None:
    """The header parser raises its own error type for some of these ("a@@b"); every one of them
    must come back as an invalid address the agent can be told about."""
    with pytest.raises(InvalidMessage, match="not a valid email address"):
        check_address(address)
