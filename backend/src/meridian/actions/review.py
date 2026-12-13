"""The reviewer: a second look at every proposal before the owner sees its card.

Two layers. Code checks catch the costly, checkable mistakes: an address nobody gave Meridian, a
meeting outside working hours or in the past, a mass email. Then the mode's reviewer model compares
the proposal with what the owner asked for (wrong person, wrong day, missing content, odd tone).

Flags only inform the owner on the card. They never approve, block or change a proposal, and a
reviewer failure is shown as a flag instead of hiding the card.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, time
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError

from meridian.llm.types import ChatRequest, ChatResponse, LLMError, Message

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MAX_RECIPIENTS = 10
MAX_MODEL_FLAGS = 3


class ReviewFlag(BaseModel):
    level: Literal["warn", "info"]
    text: str = Field(max_length=300)
    by: Literal["check", "reviewer"] = "check"


def addresses_in(text: str) -> set[str]:
    return {m.group(0).lower().rstrip(".") for m in EMAIL.finditer(text)}


def recipients(kind: str, args: dict[str, Any]) -> list[str]:
    if kind == "email":
        return [*(args.get("to") or []), *(args.get("cc") or [])]
    if kind == "event":
        return list(args.get("attendees") or [])
    return []


def _local(value: Any, zone: ZoneInfo) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def _hhmm(value: str, default: time) -> time:
    try:
        return time.fromisoformat(value)
    except ValueError:
        return default


def check(
    kind: str,
    args: dict[str, Any],
    *,
    now: datetime,
    timezone: str,
    working_hours: tuple[str, str],
    known: set[str],
    untrusted_seen: set[str],
    untrusted_sources: Iterable[str],
) -> list[ReviewFlag]:
    """Deterministic checks. ``known``: addresses from the owner, memory or trusted tools;
    ``untrusted_seen``: addresses that appeared only in content written by others."""
    flags: list[ReviewFlag] = []
    people = [p.lower() for p in recipients(kind, args)]
    is_reply = kind == "email" and bool(args.get("reply_to_thread_id"))
    sources = ", ".join(sorted(untrusted_sources)) or "other people's content"
    for person in dict.fromkeys(people):
        if person in known or is_reply:
            continue
        if person in untrusted_seen:
            flags.append(
                ReviewFlag(
                    level="warn",
                    text=f"{person} only appeared in content from {sources}, not in your message, "
                    "contacts or memory. Check it is the right person.",
                )
            )
        else:
            flags.append(
                ReviewFlag(
                    level="warn",
                    text=f"Meridian didn't see {person} anywhere (not in your message, contacts, memory "
                    "or any email). The address may be made up.",
                )
            )
    if kind == "email" and len(people) > MAX_RECIPIENTS:
        flags.append(ReviewFlag(level="warn", text=f"Goes to {len(people)} people."))
    if kind in ("event", "event_update"):
        zone = ZoneInfo(timezone)
        start, end = _local(args.get("start"), zone), _local(args.get("end"), zone)
        if start is not None:
            day_start = _hhmm(working_hours[0], time(9))
            day_end = _hhmm(working_hours[1], time(17, 30))
            finish = end or start
            if start < now.astimezone(zone):
                flags.append(ReviewFlag(level="warn", text="Starts in the past."))
            if start.weekday() >= 5:
                flags.append(ReviewFlag(level="info", text=f"On a {start:%A}."))
            if start.time() < day_start or finish.time() > day_end or finish.date() != start.date():
                flags.append(
                    ReviewFlag(
                        level="info",
                        text=f"Outside your working hours ({working_hours[0]}-{working_hours[1]}).",
                    )
                )
    return flags


# The verdict comes first (also when a model server sorts the fields by name) and decides: a
# reviewer that only had a list to fill wrote a note on a card that was fine ("The time has been
# updated to 6pm as requested"), and the owner saw it as a warning.
FINE = "does_what_was_asked"
REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        FINE: {"type": "boolean"},
        "flags": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "string", "enum": ["warn", "info"]},
                    "text": {"type": "string"},
                },
                "required": ["level", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": [FINE, "flags"],
    "additionalProperties": False,
}

ModelCall = Callable[[ChatRequest], Awaitable[ChatResponse]]


def _for_review(args: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in args.items() if k != "approval_token" and v not in (None, "", [])}


async def model_review(
    call: ModelCall,
    *,
    system: str,
    request: str,
    owner_note: str,
    now: str,
    kind: str,
    title: str,
    args: dict[str, Any],
    found: list[ReviewFlag],
    beside: Iterable[str] = (),
) -> list[ReviewFlag]:
    """Ask the reviewer model for problems the code checks can't see. Never raises.

    ``beside``: the titles of the other cards waiting in the conversation. One request is often
    spread over several cards (an email each to three people), and a reviewer shown one of them
    alone reported that the other two people were missing.
    """
    already = "\n".join(f"- {f.text}" for f in found) or "- none"
    others = "\n".join(f"- {t}" for t in beside)
    task = (
        f"Current time: {now}\n\nThe owner asked:\n{request or '(not available)'}\n\n"
        f"What Meridian knows about the owner:\n{owner_note or '(nothing)'}\n\n"
        f"Proposed {kind}: {title}\n{json.dumps(_for_review(args), ensure_ascii=False, indent=1)}\n\n"
        + (f"Other cards already waiting for the owner beside this one:\n{others}\n\n" if others else "")
        + f"Already flagged by code checks (don't repeat):\n{already}"
    )
    try:
        response = await call(
            ChatRequest(
                model="",
                system=system,
                messages=[Message.user(task)],
                output_schema=("Review", REVIEW_SCHEMA),
                max_tokens=600,
            )
        )
        answer = json.loads(response.text)
        raw = [] if answer.get(FINE) is True else answer.get("flags", [])
        flags = [ReviewFlag(level=f["level"], text=str(f["text"])[:300], by="reviewer") for f in raw]
    except (json.JSONDecodeError, ValidationError, KeyError, TypeError, AttributeError):
        return [
            ReviewFlag(level="info", text="The automatic review gave an unreadable answer.", by="reviewer")
        ]
    except LLMError:  # a reviewer outage must not hide the card (budget and cancellation propagate)
        return [ReviewFlag(level="info", text="The automatic review couldn't run.", by="reviewer")]
    return flags[:MAX_MODEL_FLAGS]
