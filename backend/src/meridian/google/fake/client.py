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

from meridian.google.mime import build_mime
from meridian.google.models import (
    Attendee,
    BusyInterval,
    ConflictError,
    Contact,
    Event,
    EventChanges,
    Message,
    MessageSummary,
    NewEvent,
    NewTask,
    NotFoundError,
    OutgoingMessage,
    Person,
    Profile,
    SentMessage,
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
    # "a OR b" groups: for each group, one of its alternatives has to match.
    any_of: list[list[_Query]] = field(default_factory=list)


_DURATION = re.compile(r"^(\d+)([dhmy])$")
_UNITS = {"d": timedelta(days=1), "h": timedelta(hours=1), "m": timedelta(days=30), "y": timedelta(days=365)}


def _duration(value: str) -> timedelta | None:
    match = _DURATION.match(value.lower())
    return int(match.group(1)) * _UNITS[match.group(2)] if match else None


def _add(q: _Query, token: str) -> None:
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


def parse_query(query: str) -> _Query:
    """Parse the Gmail search operators FakeGoogle supports. Unknown operators are free text.
    As in Gmail, terms are ANDed, and ``a OR b OR c`` matches any one of them."""
    q = _Query()
    try:
        tokens = shlex.split(query)
    except ValueError:
        tokens = query.split()
    tokens = [t for t in tokens if t not in ("(", ")", "AND")]
    index = 0
    while index < len(tokens):
        if tokens[index] == "OR":
            index += 1
            continue
        chain = [tokens[index]]
        while index + 2 < len(tokens) and tokens[index + 1] == "OR":
            chain.append(tokens[index + 2])
            index += 2
        index += 1
        if len(chain) == 1:
            _add(q, chain[0])
            continue
        alternatives = []
        for token in chain:
            one = _Query()
            _add(one, token)
            alternatives.append(one)
        q.any_of.append(alternatives)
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
        self._auto_replies: dict[str, str] = {
            k.lower(): v for k, v in (persona.get("auto_replies") or {}).items()
        }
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

    def clock(self) -> datetime:
        return self.now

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
            and all(any(self._matches(m, one) for one in group) for group in q.any_of)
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

    # ------------------------------------------------------------------ writes

    async def send_message(self, message: OutgoingMessage) -> SentMessage:
        mime = build_mime(message, sender=self._profile.email, sender_name=self._profile.name)
        self.calls.append(("send_message", message.model_dump()))
        existing = await self.find_sent(message.message_id)
        if existing:  # Gmail would happily send a duplicate; the fake records it to catch that in tests.
            self.calls.append(("duplicate_send", {"message_id": message.message_id}))
        n = len(self._messages) + 1
        thread_id = message.thread_id or f"t-sent-{n}"
        sent = Message(
            id=f"sent-{n}",
            thread_id=thread_id,
            sender=Person(email=self._profile.email, name=self._profile.name),
            to=[Person(email=a) for a in message.to],
            cc=[Person(email=a) for a in message.cc],
            subject=str(mime["Subject"]),
            snippet=" ".join(message.body.split())[:140],
            date=datetime.now(UTC),
            labels=["SENT"],
            body=message.body,
            rfc822_message_id=message.message_id,
        )
        self._messages.append(sent)
        for address in message.to:
            if text := self._auto_replies.get(address.lower()):
                self.add_reply(thread_id, address, text)
        return SentMessage(id=sent.id, thread_id=thread_id, rfc822_message_id=message.message_id)

    def add_reply(self, thread_id: str, sender: str, body: str, name: str = "") -> Message:
        """Simulate someone answering in a thread (tests, evals and demo auto-replies)."""
        earlier = [m for m in self._messages if m.thread_id == thread_id]
        if not earlier:
            raise NotFoundError(f"Thread {thread_id}")
        contact = next((c for c in [*self._contacts, *self._other] if sender.lower() in c.emails), None)
        n = len(self._messages) + 1
        reply = Message(
            id=f"reply-{n}",
            thread_id=thread_id,
            sender=Person(email=sender.lower(), name=name or (contact.name if contact else "")),
            to=[Person(email=self._profile.email, name=self._profile.name)],
            subject="Re: " + earlier[0].subject.removeprefix("Re: "),
            snippet=" ".join(body.split())[:140],
            date=datetime.now(UTC) + timedelta(seconds=1),
            labels=["INBOX", "UNREAD"],
            unread=True,
            body=body,
            rfc822_message_id=f"<reply-{n}@{sender.split('@')[-1]}>",
        )
        self._messages.append(reply)
        return reply

    async def find_sent(self, rfc822_message_id: str) -> SentMessage | None:
        for m in self._messages:
            if m.rfc822_message_id == rfc822_message_id and "SENT" in m.labels:
                return SentMessage(id=m.id, thread_id=m.thread_id, rfc822_message_id=m.rfc822_message_id)
        return None

    def _find_event(self, event_id: str) -> Event:
        for e in self._events:
            if e.id == event_id and e.status != "cancelled":
                return e
        raise NotFoundError(f"Event {event_id}")

    async def get_event(self, event_id: str) -> Event:
        return self._find_event(event_id)

    async def create_event(self, event: NewEvent, *, notify: bool = True) -> Event:
        self.calls.append(("create_event", {**event.model_dump(mode="json"), "notify": notify}))
        if any(e.id == event.id for e in self._events):
            raise ConflictError(f"Event {event.id}")
        created = Event(
            id=event.id,
            title=event.title,
            start=event.start.astimezone(UTC),
            end=event.end.astimezone(UTC),
            location=event.location,
            description=event.description,
            attendees=[Attendee(email=self._profile.email, organizer=True, is_self=True, response="accepted")]
            + [Attendee(email=a) for a in event.attendees],
            meet_link=f"https://meet.google.com/new-{event.id[:4]}-{event.id[4:8]}"
            if event.add_meet
            else None,
            html_link=f"https://calendar.google.com/calendar/event?eid={event.id}",
        )
        self._events.append(created)
        return created

    async def update_event(self, event_id: str, changes: EventChanges, *, notify: bool = True) -> Event:
        self.calls.append(
            ("update_event", {"id": event_id, **changes.model_dump(mode="json"), "notify": notify})
        )
        current = self._find_event(event_id)
        update: dict[str, Any] = {
            k: v for k, v in changes.model_dump(exclude={"timezone", "attendees"}).items() if v is not None
        }
        if changes.attendees is not None:
            update["attendees"] = [a for a in current.attendees if a.is_self] + [
                Attendee(email=e) for e in changes.attendees
            ]
        updated = current.model_copy(update=update)
        self._events[self._events.index(current)] = updated
        return updated

    async def cancel_event(self, event_id: str, *, notify: bool = True) -> None:
        self.calls.append(("cancel_event", {"id": event_id, "notify": notify}))
        current = self._find_event(event_id)
        self._events[self._events.index(current)] = current.model_copy(update={"status": "cancelled"})

    def _find_task(self, list_id: str, task_id: str) -> Task:
        for t in self._tasks:
            if t.id == task_id and t.list_id == list_id:
                return t
        raise NotFoundError(f"Task {task_id}")

    async def create_task(self, task: NewTask) -> Task:
        self.calls.append(("create_task", task.model_dump(mode="json")))
        if task.list_id not in {tl.id for tl in self._task_lists}:
            raise NotFoundError(f"Task list {task.list_id}")
        created = Task(
            id=f"k-new-{len(self._tasks) + 1}",
            list_id=task.list_id,
            title=task.title,
            notes=task.notes,
            due=task.due,
        )
        self._tasks.append(created)
        return created

    async def set_task_completed(self, list_id: str, task_id: str, completed: bool) -> Task:
        self.calls.append(("set_task_completed", {"list_id": list_id, "id": task_id, "completed": completed}))
        current = self._find_task(list_id, task_id)
        updated = current.model_copy(
            update={"completed": completed, "completed_at": datetime.now(UTC) if completed else None}
        )
        self._tasks[self._tasks.index(current)] = updated
        return updated

    async def delete_task(self, list_id: str, task_id: str) -> None:
        self.calls.append(("delete_task", {"list_id": list_id, "id": task_id}))
        self._tasks.remove(self._find_task(list_id, task_id))
