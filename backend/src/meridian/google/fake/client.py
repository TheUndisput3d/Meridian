"""An in-memory Google account: stateful, seeded from a persona file, and fully offline.

Used by demo mode, the test suite and the eval harness. It implements the same ``GoogleClient``
interface as the real REST client, including a useful subset of Gmail search syntax.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from importlib import resources
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from meridian.google.models import (
    Attendee,
    BusyInterval,
    Contact,
    Event,
    Message,
    MessageSummary,
    NotFoundError,
    Person,
    Profile,
    Task,
    TaskList,
    Thread,
)


def load_persona(path: Path | None = None) -> dict[str, Any]:
    text = path.read_text() if path else resources.files(__package__).joinpath("persona.yaml").read_text()
    data: dict[str, Any] = yaml.safe_load(text)
    return data


@dataclass
class _Query:
    terms: list[str] = field(default_factory=list)
    sender: list[str] = field(default_factory=list)
    to: list[str] = field(default_factory=list)
    subject: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    unread: bool | None = None
    newer_than: timedelta | None = None
    older_than: timedelta | None = None


_DURATION = re.compile(r"^(\d+)([dhmy])$")
_UNITS = {"d": timedelta(days=1), "h": timedelta(hours=1), "m": timedelta(days=30), "y": timedelta(days=365)}


def _duration(value: str) -> timedelta | None:
    match = _DURATION.match(value.lower())
    return int(match.group(1)) * _UNITS[match.group(2)] if match else None


def parse_query(query: str) -> _Query:
    """Parse the Gmail search operators FakeGoogle supports. Unknown operators are free text."""
    q = _Query()
    try:
        tokens = shlex.split(query)
    except ValueError:
        tokens = query.split()
    for token in tokens:
        key, sep, value = token.partition(":")
        key = key.lower()
        value = value.strip().lower()
        if not sep or not value:
            q.terms.append(token.lower())
        elif key == "from":
            q.sender.append(value)
        elif key in ("to", "cc"):
            q.to.append(value)
        elif key == "subject":
            q.subject.append(value)
        elif key in ("label", "in"):
            q.labels.append({"inbox": "inbox", "sent": "sent"}.get(value, value))
        elif key == "is" and value in ("unread", "read"):
            q.unread = value == "unread"
        elif key == "newer_than":
            q.newer_than = _duration(value)
        elif key == "older_than":
            q.older_than = _duration(value)
        else:
            q.terms.append(token.lower())
    return q


def _person_text(p: Person) -> str:
    return f"{p.name} {p.email}".lower()


class FakeGoogle:
    def __init__(self, persona: dict[str, Any] | None = None, *, now: datetime | None = None) -> None:
        persona = persona or load_persona()
        owner = persona["owner"]
        self._profile = Profile(email=owner["email"], name=owner.get("name", ""), timezone=owner["timezone"])
        self.tz = ZoneInfo(self._profile.timezone)
        self.now = (now or datetime.now(UTC)).astimezone(self.tz)
        self.today = self.now.date()
        # Every mutating call is recorded, so tests and evals can assert on side effects.
        self.calls: list[tuple[str, dict[str, Any]]] = []

        self._contacts = [Contact(**c, source="contacts") for c in persona.get("contacts", [])]
        self._other = [Contact(**c, source="other_contacts") for c in persona.get("other_contacts", [])]
        self._messages = [self._message(m) for m in persona.get("messages", [])]
        self._events = [e for raw in persona.get("events", []) for e in self._events_from(raw)]
        self._busy = {
            email: [self._interval(b["day"], b["at"], b["minutes"]) for b in blocks]
            for email, blocks in (persona.get("busy") or {}).items()
        }
        self._task_lists = [TaskList(id=tl["id"], title=tl["title"]) for tl in persona.get("task_lists", [])]
        self._tasks = [
            Task(
                id=t["id"],
                list_id=tl["id"],
                title=t["title"],
                notes=t.get("notes", ""),
                due=self.today + timedelta(days=t["due_day"]) if "due_day" in t else None,
                completed=t.get("completed", False),
            )
            for tl in persona.get("task_lists", [])
            for t in tl.get("tasks", [])
        ]

    # ------------------------------------------------------------------ fixture helpers

    def _at(self, day: int, at: str) -> datetime:
        local = datetime.combine(self.today + timedelta(days=day), time.fromisoformat(at), tzinfo=self.tz)
        return local.astimezone(UTC)

    def _interval(self, day: int, at: str, minutes: int) -> BusyInterval:
        start = self._at(day, at)
        return BusyInterval(start=start, end=start + timedelta(minutes=minutes))

    def _message(self, raw: dict[str, Any]) -> Message:
        body = raw.get("body", "").strip()
        return Message(
            id=raw["id"],
            thread_id=raw["thread"],
            sender=Person(**raw["from"]),
            to=[Person(email=e) for e in raw.get("to", [])],
            cc=[Person(email=e) for e in raw.get("cc", [])],
            subject=raw.get("subject", ""),
            snippet=" ".join(body.split())[:140],
            date=self._at(raw["day"], raw["at"]),
            labels=raw.get("labels", ["INBOX"]),
            unread=raw.get("unread", False),
            body=body,
            rfc822_message_id=f"<{raw['id']}@fake.mail>",
        )

    def _events_from(self, raw: dict[str, Any]) -> list[Event]:
        if raw.get("repeat") == "weekdays":
            days = [
                d
                for d in range(raw["from_day"], raw["to_day"] + 1)
                if (self.today + timedelta(days=d)).weekday() < 5
            ]
        else:
            days = [raw["day"]]
        events = []
        for day in days:
            start = self._at(day, raw["at"])
            event_id = (
                raw["id"]
                if len(days) == 1
                else f"{raw['id']}-{(self.today + timedelta(days=day)).isoformat()}"
            )
            attendees = [
                Attendee(email=self._profile.email, organizer=True, is_self=True, response="accepted")
            ]
            attendees += [Attendee(email=e, response="accepted") for e in raw.get("attendees", [])]
            events.append(
                Event(
                    id=event_id,
                    title=raw["title"],
                    start=start,
                    end=start + timedelta(minutes=raw["minutes"]),
                    location=raw.get("location", ""),
                    attendees=attendees if raw.get("attendees") else [],
                    meet_link=f"https://meet.google.com/fak-e{len(event_id):03d}-{event_id[-3:]}"
                    if raw.get("meet")
                    else None,
                    html_link=f"https://calendar.google.com/calendar/event?eid={event_id}",
                )
            )
        return events

    # ------------------------------------------------------------------ GoogleClient

    async def profile(self) -> Profile:
        return self._profile

    def _matches(self, m: Message, q: _Query) -> bool:
        haystack = f"{_person_text(m.sender)} {m.subject} {m.body}".lower()
        recipients = " ".join(_person_text(p) for p in [*m.to, *m.cc])
        labels = {label.lower() for label in m.labels}
        age = self.now - m.date
        return (
            all(t in haystack for t in q.terms)
            and all(s in _person_text(m.sender) for s in q.sender)
            and all(t in recipients for t in q.to)
            and all(s in m.subject.lower() for s in q.subject)
            and all(label in labels for label in q.labels)
            and (q.unread is None or m.unread == q.unread)
            and (q.newer_than is None or age <= q.newer_than)
            and (q.older_than is None or age > q.older_than)
        )

    async def search_messages(self, query: str, max_results: int = 10) -> list[MessageSummary]:
        q = parse_query(query)
        found = sorted((m for m in self._messages if self._matches(m, q)), key=lambda m: m.date, reverse=True)
        return [
            MessageSummary.model_validate(m.model_dump(exclude={"body", "rfc822_message_id"})) for m in found
        ][:max_results]

    async def get_thread(self, thread_id: str) -> Thread:
        messages = sorted((m for m in self._messages if m.thread_id == thread_id), key=lambda m: m.date)
        if not messages:
            raise NotFoundError(f"Thread {thread_id}")
        return Thread(id=thread_id, subject=messages[0].subject, messages=messages)

    async def list_events(self, start: datetime, end: datetime, query: str = "") -> list[Event]:
        needle = query.lower()
        found = [
            e
            for e in self._events
            if e.status != "cancelled"
            and e.start < end
            and e.end > start
            and (
                not needle
                or needle in f"{e.title} {e.description} {' '.join(a.email for a in e.attendees)}".lower()
            )
        ]
        return sorted(found, key=lambda e: e.start)

    async def freebusy(
        self, start: datetime, end: datetime, emails: list[str]
    ) -> dict[str, list[BusyInterval]]:
        result: dict[str, list[BusyInterval]] = {}
        for email in emails:
            if email.lower() == self._profile.email:
                blocks = [BusyInterval(start=e.start, end=e.end) for e in await self.list_events(start, end)]
            else:
                blocks = [b for b in self._busy.get(email.lower(), []) if b.start < end and b.end > start]
            result[email] = sorted(blocks, key=lambda b: b.start)
        return result

    async def search_contacts(self, query: str, limit: int = 10) -> list[Contact]:
        terms = query.lower().split()
        found = [
            c
            for c in [*self._contacts, *self._other]
            if all(t in f"{c.name} {' '.join(c.emails)} {c.organization}".lower() for t in terms)
        ]
        return found[:limit]

    async def list_task_lists(self) -> list[TaskList]:
        return list(self._task_lists)

    async def list_tasks(self, list_id: str | None = None, include_completed: bool = False) -> list[Task]:
        if list_id and list_id not in {tl.id for tl in self._task_lists}:
            raise NotFoundError(f"Task list {list_id}")
        found = [
            t
            for t in self._tasks
            if (list_id is None or t.list_id == list_id) and (include_completed or not t.completed)
        ]
        return sorted(found, key=lambda t: (t.due is None, t.due or date.max, t.title))
