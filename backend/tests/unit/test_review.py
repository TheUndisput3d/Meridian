"""The proposal reviewer: code checks and the model review."""

import json
from datetime import UTC, datetime

import pytest

from meridian.actions.review import ReviewFlag, addresses_in, check, model_review
from meridian.llm.types import ChatRequest, ChatResponse, LLMError, Message, Usage

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)  # a Friday


def run_check(kind, args, *, known=(), untrusted=(), sources=()):
    return check(
        kind,
        args,
        now=NOW,
        timezone="Europe/London",
        working_hours=("09:00", "17:30"),
        known=set(known),
        untrusted_seen=set(untrusted),
        untrusted_sources=sources,
    )


def texts(flags):
    return [f.text for f in flags]


def test_known_recipients_pass() -> None:
    email = {"to": ["Dana@Acme.example"], "subject": "Late", "body": "10 min"}
    assert run_check("email", email, known={"dana@acme.example"}) == []


def test_recipients_from_untrusted_content_or_nowhere_are_flagged() -> None:
    email = {"to": ["x@evil.example", "ghost@nowhere.example"], "subject": "s", "body": "b"}
    flags = run_check("email", email, untrusted={"x@evil.example"}, sources=["gmail"])
    assert all(f.level == "warn" for f in flags)
    assert "x@evil.example only appeared in content from gmail" in flags[0].text
    assert "didn't see ghost@nowhere.example anywhere" in flags[1].text


def test_replies_on_a_thread_are_not_flagged_for_their_recipients() -> None:
    reply = {"to": ["sender@acme.example"], "subject": "Re: x", "body": "yes", "reply_to_thread_id": "t1"}
    assert run_check("email", reply, untrusted={"sender@acme.example"}) == []


def test_mass_emails_are_flagged() -> None:
    people = [f"p{i}@acme.example" for i in range(11)]
    flags = run_check("email", {"to": people, "subject": "s", "body": "b"}, known=people)
    assert texts(flags) == ["Goes to 11 people."]


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2026-12-14T10:00", "2026-12-14T10:30", []),  # Monday, working hours
        ("2026-12-14T08:00", "2026-12-14T08:30", ["Outside your working hours (09:00-17:30)."]),
        ("2026-12-14T17:00", "2026-12-14T18:00", ["Outside your working hours (09:00-17:30)."]),
        ("2026-12-12T10:00", "2026-12-12T10:30", ["On a Saturday."]),
        ("2026-12-10T10:00", "2026-12-10T10:30", ["Starts in the past."]),
    ],
)
def test_event_times(start, end, expected) -> None:
    event = {"title": "Sync", "start": start, "end": end, "attendees": ["sam@acme.example"]}
    assert texts(run_check("event", event, known={"sam@acme.example"})) == expected


def test_addresses_in_text() -> None:
    assert addresses_in("Mail Tom <tom@lettings.example>. Or sam@x.co.uk.") == {
        "tom@lettings.example",
        "sam@x.co.uk",
    }


def response(text: str) -> ChatResponse:
    return ChatResponse(
        model="m",
        text=text,
        tool_calls=[],
        stop_reason="end_turn",
        usage=Usage(),
        message=Message(role="assistant", text=text),
    )


async def review_with(reply):
    seen = []

    async def call(request):
        seen.append(request)
        if isinstance(reply, Exception):
            raise reply
        return response(reply)

    flags = await model_review(
        call,
        system="review",
        request="Email Sam the list",
        owner_note="",
        now="2026-12-11T12:00",
        kind="email",
        title="Email to sam@x.example",
        args={"to": ["sam@x.example"], "body": "Hi", "approval_token": "secret", "cc": None},
        found=[ReviewFlag(level="info", text="On a Saturday.")],
    )
    return flags, seen


async def test_the_reviewer_is_told_about_the_cards_beside_this_one() -> None:
    """One request, three emails: the reviewer of one card must not report the other two missing."""
    seen: list[ChatRequest] = []

    async def call(request: ChatRequest) -> ChatResponse:
        seen.append(request)
        return response('{"flags": []}')

    common = {
        "system": "review",
        "request": "say hi to all three",
        "owner_note": "",
        "now": "now",
        "kind": "email",
        "title": "Email to c@x.example: Hi",
        "args": {"to": ["c@x.example"], "body": "hi"},
        "found": [],
    }
    await model_review(call, **common, beside=["Email to a@x.example: Hi", "Email to b@x.example: Hi"])
    task = seen[0].messages[0].text
    assert "Other cards already waiting for the owner beside this one:" in task
    assert "- Email to a@x.example: Hi\n- Email to b@x.example: Hi" in task
    await model_review(call, **common)
    assert "Other cards" not in seen[1].messages[0].text


async def test_model_review_returns_at_most_three_flags_marked_as_the_reviewers() -> None:
    reply = json.dumps({"flags": [{"level": "warn", "text": f"problem {i}"} for i in range(5)]})
    flags, seen = await review_with(reply)
    assert [f.text for f in flags] == ["problem 0", "problem 1", "problem 2"]
    assert {f.by for f in flags} == {"reviewer"}
    task = seen[0].messages[0].text
    assert "Email Sam the list" in task
    assert "On a Saturday." in task  # told what the code checks found
    assert "secret" not in task  # no approval token
    assert "cc" not in task  # no empty fields
    assert seen[0].output_schema[0] == "Review"


async def test_a_card_judged_fine_gets_no_notes() -> None:
    """The verdict decides. A note written beside "it does what was asked" is not a problem."""
    reply = json.dumps(
        {
            "does_what_was_asked": True,
            "flags": [{"level": "info", "text": "The time was changed to 6pm as requested."}],
        }
    )
    flags, seen = await review_with(reply)
    assert flags == []
    schema = seen[0].output_schema[1]
    assert schema["required"] == ["does_what_was_asked", "flags"]
    assert next(iter(schema["properties"])) == "does_what_was_asked"
    problem = json.dumps({"does_what_was_asked": False, "flags": [{"level": "warn", "text": "Wrong day."}]})
    flags, _ = await review_with(problem)
    assert texts(flags) == ["Wrong day."]


async def test_model_review_failures_become_a_visible_note() -> None:
    flags, _ = await review_with("not json")
    assert texts(flags) == ["The automatic review gave an unreadable answer."]
    flags, _ = await review_with(LLMError("down", retryable=True))
    assert texts(flags) == ["The automatic review couldn't run."]
    assert (await review_with('{"flags": []}'))[0] == []
