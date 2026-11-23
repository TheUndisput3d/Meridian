"""Follow-ups: watch a sent email's thread for the reply, and turn a chosen time into a booking card.

Flow: the mail agent sends an email with ``await_reply`` (for example one offering three times from
``find_slots``). Once the owner approves and it is sent, a FollowUp row records the thread. A periodic
job reads the thread through the Gmail MCP server; when a recipient answers, the owner is notified, and if
the reply clearly picks one of the offered times, a ready create_event proposal is waiting in Approvals.

Matching the reply to a time is deterministic (option numbers, ordinals, weekdays, dates and times), so
a vague answer never books the wrong slot: it just notifies the owner.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.actions.models import Proposal
from meridian.actions.proposals import NewProposal, build
from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob
from meridian.core.logging import get_logger
from meridian.core.models import utcnow
from meridian.mcp_host.hub_client import HubCallError, HubClient
from meridian.notifications.service import notify
from meridian.workflows.models import FollowUp

log = get_logger(__name__)
CHECK_JOB = "followups.check"
WATCH_FOR = timedelta(days=14)

# The parameters of calendar.create_event, in full: the approval hash covers every one of them.
CREATE_EVENT_SCHEMA: dict[str, Any] = {
    "properties": {
        name: {}
        for name in (
            "title",
            "start",
            "end",
            "attendees",
            "description",
            "location",
            "add_meet",
            "notify_guests",
        )
    }
}

# --------------------------------------------------------------------------- reply matching

WEEKDAYS = {
    name: i
    for i, names in enumerate(
        [
            ("monday", "mon"),
            ("tuesday", "tue", "tues"),
            ("wednesday", "wed"),
            ("thursday", "thu", "thur", "thurs"),
            ("friday", "fri"),
            ("saturday", "sat"),
            ("sunday", "sun"),
        ]
    )
    for name in names
}
ORDINALS = {
    "first": 0,
    "1st": 0,
    "second": 1,
    "2nd": 1,
    "third": 2,
    "3rd": 2,
    "fourth": 3,
    "4th": 3,
    "fifth": 4,
}
NEGATIVE = re.compile(
    r"\b(none of|neither|no good|don'?t work|doesn'?t work|can'?t (do|make)|cannot (do|make)|not available|"
    r"won'?t work)\b"
)
OPTION = re.compile(r"\b(?:option|slot|number|no\.?|#)\s*(\d)\b")
TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b(\d{1,2}):(\d{2})\b")
DAY_OF_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b")


def new_text(body: str) -> str:
    """The reply's own words: quoted history ("> ..." and everything after "On ... wrote:") removed."""
    lines = []
    for line in body.splitlines():
        if re.match(r"^\s*on .+wrote:\s*$", line, re.IGNORECASE) or line.strip().startswith("-----Original"):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()


@dataclass(frozen=True)
class Match:
    index: int | None
    reason: str


def _local(value: str, tz: ZoneInfo | None) -> datetime:
    """Slots carry the owner's UTC offset from the calendar server, so by default they are used as-is."""
    moment = datetime.fromisoformat(value)
    return moment.astimezone(tz) if tz else moment


def match_reply(body: str, slots: list[dict[str, Any]], tz: ZoneInfo | None = None) -> Match:
    """Which offered slot the reply picks, if exactly one fits everything it mentions."""
    text = new_text(body).lower()
    if not slots or not text:
        return Match(None, "nothing to match")
    starts = [_local(s["start"], tz) for s in slots]

    if (m := OPTION.search(text)) and 1 <= int(m.group(1)) <= len(slots):
        return Match(int(m.group(1)) - 1, f"option {m.group(1)}")
    ordinals = {ORDINALS[w] for w in re.findall(r"\b(" + "|".join(ORDINALS) + r")\b", text)}
    if len(ordinals) == 1 and (i := next(iter(ordinals))) < len(slots):
        return Match(i, "ordinal")

    weekdays = {WEEKDAYS[w] for w in re.findall(r"\b(" + "|".join(WEEKDAYS) + r")\b", text)}
    times = set()
    for h12, m12, meridiem, h24, m24 in TIME.findall(text):
        if meridiem:
            hour = int(h12) % 12 + (12 if meridiem == "pm" else 0)
            times.add((hour, int(m12 or 0)))
        else:
            times.add((int(h24), int(m24)))
    days = {int(d) for d in DAY_OF_MONTH.findall(text)}
    if not (weekdays or times or days):
        return Match(None, "the reply does not name a time")

    fits = [
        i
        for i, start in enumerate(starts)
        if (not weekdays or start.weekday() in weekdays)
        and (not times or (start.hour, start.minute) in times)
        and (not days or start.day in days)
    ]
    if NEGATIVE.search(text) and len(fits) != 1:
        return Match(None, "the reply declines the times offered")
    if len(fits) == 1:
        return Match(fits[0], "named day or time")
    return Match(None, "ambiguous" if fits else "no offered time matches")


# --------------------------------------------------------------------------- starting a watch


def start_followup(session: AsyncSession, proposal: Proposal, result: dict[str, Any]) -> FollowUp | None:
    """Called by the executor in the transaction that marks a send as succeeded."""
    if not proposal.context.get("await_reply") or not result.get("thread_id") or not result.get("message_id"):
        return None
    args = proposal.arguments
    subject = str(args.get("subject") or "")
    recipients = [a.lower() for a in [*(args.get("to") or []), *(args.get("cc") or [])]]
    followup = FollowUp(
        id=uuid.uuid4(),
        proposal_id=proposal.id,
        conversation_id=proposal.conversation_id,
        thread_id=str(result["thread_id"]),
        sent_message_id=str(result["message_id"]),
        recipients=recipients,
        subject=subject,
        slots=list(proposal.context.get("slots") or []),
        meeting={
            "title": re.sub(r"^(re|fwd?):\s*", "", subject, flags=re.IGNORECASE) or "Meeting",
            "attendees": list(args.get("to") or []),
        },
        expires_at=utcnow() + WATCH_FOR,
    )
    session.add(followup)
    return followup


# --------------------------------------------------------------------------- the watcher job


def _first_reply(thread: dict[str, Any], followup: FollowUp) -> dict[str, Any] | None:
    messages = thread.get("messages") or []
    ids = [m.get("id") for m in messages]
    after = ids.index(followup.sent_message_id) + 1 if followup.sent_message_id in ids else 0
    for message in messages[after:]:
        sender = str((message.get("sender") or {}).get("email", "")).lower()
        if sender in followup.recipients:
            return message
    return None


class FollowUpWatcher:
    def __init__(self, db: Database, hub: HubClient) -> None:
        self.db = db
        self.hub = hub

    async def __call__(self, job: ClaimedJob) -> None:
        await self.check_all()

    async def check_all(self) -> int:
        """Check every watched thread once; returns how many got a reply."""
        async with self.db.session() as session:
            rows = list(
                await session.scalars(select(FollowUp).where(FollowUp.status == "watching").limit(100))
            )
            for expired in [f for f in rows if f.expires_at <= utcnow()]:
                expired.status = "expired"
            watching = [(f.id, f.thread_id) for f in rows if f.status == "watching"]
        replied = 0
        for followup_id, thread_id in watching:
            try:
                thread = await self.hub.call("gmail", "get_thread", {"thread_id": thread_id})
            except HubCallError as error:
                log.warning("followups.check_failed", followup=str(followup_id), error=str(error))
                if error.reconnect:
                    break  # Google needs reconnecting: no point trying the others
                continue
            replied += await self._handle(followup_id, thread)
        return replied

    async def _handle(self, followup_id: uuid.UUID, thread: dict[str, Any]) -> int:
        async with self.db.session() as session:
            followup = await session.get(FollowUp, followup_id, with_for_update=True)
            if followup is None or followup.status != "watching":
                return 0
            followup.checked_at = utcnow()
            reply = _first_reply(thread, followup)
            if reply is None:
                return 0
            sender = reply.get("sender") or {}
            who = sender.get("name") or sender.get("email") or "They"
            followup.status = "replied"
            followup.reply = {
                "message_id": reply.get("id"),
                "from": sender,
                "date": reply.get("date"),
                "snippet": str(reply.get("snippet") or "")[:300],
            }
            match = match_reply(str(reply.get("body") or reply.get("snippet") or ""), followup.slots)
            followup.note = match.reason
            if match.index is None:
                notify(
                    session,
                    kind="reply",
                    title=f"{who} replied to “{followup.subject}”",
                    body=followup.reply["snippet"],
                    link=f"/c/{followup.conversation_id}" if followup.conversation_id else "/inbox",
                )
                return 1
            slot = followup.slots[match.index]
            proposal = build(
                NewProposal(
                    agent="calendar",
                    server="calendar",
                    tool="create_event",
                    arguments={
                        "title": followup.meeting.get("title") or "Meeting",
                        "start": slot["start"],
                        "end": slot["end"],
                        "attendees": followup.meeting.get("attendees") or followup.recipients,
                        "description": "",
                        "location": "",
                        "add_meet": True,
                        "notify_guests": True,
                    },
                    input_schema=CREATE_EVENT_SCHEMA,
                    untrusted_sources={"gmail"},
                    context={"slots": followup.slots, "reply": followup.reply},
                    conversation_id=followup.conversation_id,
                )
            )
            session.add(proposal)
            notify(
                session,
                kind="reply",
                title=f"{who} picked {_local(slot['start'], None):%a %d %b, %H:%M}",
                body=f"Re: {followup.subject} — the booking is ready for your approval.",
                link="/approvals",
            )
            return 1
