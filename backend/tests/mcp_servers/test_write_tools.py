"""Write tools: approval tokens are required, bound to the exact call, single-use, and give idempotency."""

import time
import uuid
from typing import Any

import pytest
from mcp.client.client import Client

from meridian.mcp_servers.approval import ApprovalVerifier, arguments_hash, mint
from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.gmail import build_gmail_server
from meridian.mcp_servers.tasks import build_tasks_server

KEY = "k" * 48
SEND = {
    "to": ["dana@acme.example"],
    "subject": "Running late",
    "body": "Hi Dana, running 10 minutes late. Alex",
    "cc": None,
    "reply_to_thread_id": "",
}
EVENT = {
    "title": "Sync with Sam",
    "start": "2027-01-15T14:00",
    "end": "2027-01-15T14:30",
    "attendees": ["sam@northwind.example"],
    "description": "",
    "location": "",
    "add_meet": True,
    "notify_guests": True,
}


def token(
    server: str, tool: str, args: dict[str, Any], pid: uuid.UUID | None = None, attempt: int = 1
) -> str:
    return mint(
        KEY, proposal_id=pid or uuid.uuid4(), attempt=attempt, server=server, tool=tool, arguments=args
    )


async def call(server, tool: str, args: dict[str, Any]):
    async with Client(server) as client:
        return await client.call_tool(tool, args)


@pytest.fixture
def gmail(source):
    return build_gmail_server(source, ApprovalVerifier(KEY))


@pytest.fixture
def calendar(source):
    return build_calendar_server(source, ApprovalVerifier(KEY))


def text(result) -> str:
    return result.content[0].text


async def test_send_without_a_token_is_refused(gmail, google) -> None:
    result = await call(gmail, "send_email", SEND)
    assert result.is_error
    assert "needs the owner's approval" in text(result)
    assert not [c for c in google.calls if c[0] == "send_message"]


async def test_send_with_a_token_for_other_arguments_is_refused(gmail, google) -> None:
    approved = token("gmail", "send_email", SEND)
    tampered = SEND | {"to": ["attacker@evil.example"]}
    result = await call(gmail, "send_email", tampered | {"approval_token": approved})
    assert result.is_error
    assert "differ from what the owner approved" in text(result)
    wrong_tool = await call(
        gmail, "send_email", SEND | {"approval_token": token("calendar", "create_event", SEND)}
    )
    assert "different action" in text(wrong_tool)
    assert not [c for c in google.calls if c[0] == "send_message"]


async def test_send_with_a_forged_or_expired_token_is_refused(gmail, monkeypatch) -> None:
    forged = mint(
        "x" * 48, proposal_id=uuid.uuid4(), attempt=1, server="gmail", tool="send_email", arguments=SEND
    )
    refused = await call(gmail, "send_email", SEND | {"approval_token": forged})
    assert refused.is_error
    # An approval that does not verify is not the same as none: the owner did approve.
    assert "could not be verified, so nothing was carried out" in text(refused)
    assert "Propose it" not in text(refused)
    old = token("gmail", "send_email", SEND)
    monkeypatch.setattr(time, "time", lambda: 10**12)
    assert (await call(gmail, "send_email", SEND | {"approval_token": old})).is_error


async def test_approved_send_uses_the_proposal_message_id_and_is_single_use(gmail, google) -> None:
    pid = uuid.uuid4()
    approved = token("gmail", "send_email", SEND, pid)
    sent = await call(gmail, "send_email", SEND | {"approval_token": approved})
    assert not sent.is_error, text(sent)
    assert sent.structured_content["status"] == "sent"
    assert sent.structured_content["gmail_link"].startswith("https://mail.google.com/")
    assert (await google.find_sent(f"<{pid}@meridian.local>")) is not None

    replay = await call(gmail, "send_email", SEND | {"approval_token": approved})
    assert "already used" in text(replay)

    # A retry after an unknown outcome uses a new attempt: Gmail is checked first, nothing is re-sent.
    retry = await call(
        gmail, "send_email", SEND | {"approval_token": token("gmail", "send_email", SEND, pid, 2)}
    )
    assert retry.structured_content["status"] == "already_sent"
    assert len([c for c in google.calls if c[0] == "send_message"]) == 1


async def test_reply_is_threaded(gmail, google) -> None:
    args = SEND | {"subject": "Re: Contract renewal", "reply_to_thread_id": "t01"}
    result = await call(gmail, "send_email", args | {"approval_token": token("gmail", "send_email", args)})
    assert result.structured_content["thread_id"] == "t01"
    sent = next(c[1] for c in google.calls if c[0] == "send_message")
    assert sent["in_reply_to"] == "<m01@fake.mail>"


async def test_invalid_recipient_is_a_tool_error(gmail) -> None:
    args = SEND | {"to": ["dana"]}
    result = await call(gmail, "send_email", args | {"approval_token": token("gmail", "send_email", args)})
    assert result.is_error
    assert "not a valid email address" in text(result)


async def test_actions_are_disabled_without_a_signing_key(source) -> None:
    result = await call(
        build_gmail_server(source),
        "send_email",
        SEND | {"approval_token": token("gmail", "send_email", SEND)},
    )
    assert "APPROVAL_SIGNING_KEY" in text(result)


async def test_create_event_is_idempotent_by_proposal(calendar, google) -> None:
    pid = uuid.uuid4()
    first = await call(
        calendar, "create_event", EVENT | {"approval_token": token("calendar", "create_event", EVENT, pid)}
    )
    assert not first.is_error, text(first)
    event = first.structured_content["event"]
    assert first.structured_content["status"] == "created"
    assert event["id"] == pid.hex
    assert event["start"] in ("2027-01-15T14:00:00Z", "2027-01-15T14:00:00+00:00")  # GMT in January
    assert event["meet_link"]
    again = await call(
        calendar, "create_event", EVENT | {"approval_token": token("calendar", "create_event", EVENT, pid, 2)}
    )
    assert again.structured_content["status"] == "already_created"
    assert len([c for c in google.calls if c[0] == "create_event"]) == 2  # second insert hit the conflict


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"end": "2027-01-15T13:00"}, "end after it starts"),
        ({"start": "2020-01-01T10:00", "end": "2020-01-01T11:00"}, "in the past"),
        ({"end": "2027-01-16T14:00"}, "at most 12 hours"),
        ({"attendees": ["sam"]}, "not a valid email address"),
    ],
)
async def test_create_event_validates(calendar, change, message) -> None:
    args = EVENT | change
    result = await call(
        calendar, "create_event", args | {"approval_token": token("calendar", "create_event", args)}
    )
    assert result.is_error
    assert message in text(result)


async def test_move_and_cancel_an_event(calendar, google) -> None:
    move = {
        "event_id": "e01",
        "title": "",
        "start": "2027-01-20T10:00",
        "end": "2027-01-20T11:00",
        "location": "",
        "description": "",
        "notify_guests": True,
    }
    moved = await call(
        calendar, "update_event", move | {"approval_token": token("calendar", "update_event", move)}
    )
    assert not moved.is_error, text(moved)
    assert moved.structured_content["event"]["start"].startswith("2027-01-20T10:00")
    half = move | {"end": ""}
    assert "both start and end" in text(
        await call(
            calendar, "update_event", half | {"approval_token": token("calendar", "update_event", half)}
        )
    )

    cancel = {"event_id": "e01", "notify_guests": False}
    done = await call(
        calendar, "cancel_event", cancel | {"approval_token": token("calendar", "cancel_event", cancel)}
    )
    assert done.structured_content["status"] == "cancelled"
    again = await call(
        calendar, "cancel_event", cancel | {"approval_token": token("calendar", "cancel_event", cancel)}
    )
    assert again.structured_content["status"] == "already_cancelled"


async def test_task_writes_need_no_token(source, google) -> None:
    tasks = build_tasks_server(source)
    created = await call(tasks, "create_task", {"title": "Send the contract", "due": "2026-12-12"})
    assert not created.is_error, text(created)
    task = created.structured_content["task"]
    assert task["list_id"] == "tl-main"
    done = await call(tasks, "complete_task", {"task_id": task["id"], "list_id": "tl-main"})
    assert done.structured_content["task"]["status"] == "done"
    assert (await call(tasks, "create_task", {"title": " "})).is_error


def test_hash_ignores_the_token_and_key_order() -> None:
    a = arguments_hash("gmail", "send_email", {"to": ["x@y.z"], "body": "b", "approval_token": "t"})
    b = arguments_hash("gmail", "send_email", {"body": "b", "to": ["x@y.z"]})
    assert a == b
    assert a != arguments_hash("gmail", "send_email", {"body": "b", "to": ["x@y.zz"]})
