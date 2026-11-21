"""The real Google backend: Gmail, Calendar, People and Tasks REST APIs over httpx.

Async REST rather than google-api-python-client (which is synchronous): one HTTP client, simple to
fake in tests, and no thread pool. Only the fields Meridian uses are requested and parsed.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import html
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time
from email.utils import getaddresses
from typing import Any

import httpx

from meridian.google.mime import build_mime, to_raw
from meridian.google.models import (
    Attendee,
    BusyInterval,
    ConflictError,
    Contact,
    Event,
    EventChanges,
    GoogleError,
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

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3"
PEOPLE = "https://people.googleapis.com/v1"
TASKS = "https://tasks.googleapis.com/tasks/v1"

METADATA_HEADERS = ("From", "To", "Cc", "Subject", "Date", "Message-ID")
CONCURRENCY = 6

TokenProvider = Callable[[], Awaitable[str]]


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _people(value: str) -> list[Person]:
    return [Person(name=name, email=email) for name, email in getaddresses([value]) if email]


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


_TAGS = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def html_to_text(markup: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", markup, flags=re.I)
    text = html.unescape(_TAGS.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def body_text(payload: dict[str, Any]) -> str:
    """The best plain-text body of a MIME tree: text/plain if any part has it, else stripped HTML."""
    plain: list[str] = []
    rich: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_b64(data))
        elif data and mime == "text/html":
            rich.append(html_to_text(_b64(data)))
        for child in part.get("parts", []) or []:
            if child.get("filename"):
                continue  # attachments
            walk(child)

    walk(payload)
    return ("\n".join(plain) if plain else "\n".join(rich)).strip()


def _summary(raw: dict[str, Any]) -> MessageSummary:
    headers = _headers(raw.get("payload", {}))
    senders = _people(headers.get("from", ""))
    labels = raw.get("labelIds", [])
    return MessageSummary(
        id=raw["id"],
        thread_id=raw["threadId"],
        sender=senders[0] if senders else Person(email="unknown"),
        to=_people(headers.get("to", "")),
        cc=_people(headers.get("cc", "")),
        subject=headers.get("subject", ""),
        snippet=html.unescape(raw.get("snippet", "")),
        date=datetime.fromtimestamp(int(raw.get("internalDate", 0)) / 1000, tz=UTC),
        labels=labels,
        unread="UNREAD" in labels,
    )


def _when(value: dict[str, Any]) -> tuple[datetime, bool]:
    if "dateTime" in value:
        return datetime.fromisoformat(value["dateTime"]), False
    return datetime.combine(date.fromisoformat(value["date"]), time(), tzinfo=UTC), True


def _event(raw: dict[str, Any]) -> Event:
    start, all_day = _when(raw["start"])
    end, _ = _when(raw["end"])
    meet = raw.get("hangoutLink") or next(
        (
            p["uri"]
            for p in raw.get("conferenceData", {}).get("entryPoints", [])
            if p.get("entryPointType") == "video"
        ),
        None,
    )
    return Event(
        id=raw["id"],
        title=raw.get("summary", "(no title)"),
        start=start,
        end=end,
        all_day=all_day,
        location=raw.get("location", ""),
        description=raw.get("description", ""),
        attendees=[
            Attendee(
                email=a["email"],
                name=a.get("displayName", ""),
                response=a.get("responseStatus", "needsAction"),
                optional=a.get("optional", False),
                organizer=a.get("organizer", False),
                is_self=a.get("self", False),
            )
            for a in raw.get("attendees", [])
            if "email" in a
        ],
        meet_link=meet,
        html_link=raw.get("htmlLink", ""),
        status=raw.get("status", "confirmed"),
    )


def _contact(raw: dict[str, Any], source: str) -> Contact | None:
    person = raw.get("person", raw)
    emails = [e["value"] for e in person.get("emailAddresses", []) if e.get("value")]
    if not emails:
        return None
    names = person.get("names", [])
    return Contact(
        name=names[0].get("displayName", emails[0]) if names else emails[0],
        emails=emails,
        phones=[p["value"] for p in person.get("phoneNumbers", []) if p.get("value")],
        organization=next((o.get("name", "") for o in person.get("organizations", [])), ""),
        source=source,  # type: ignore[arg-type]
    )


def _task(raw: dict[str, Any], list_id: str) -> Task:
    due = raw.get("due")
    completed = raw.get("completed")
    return Task(
        id=raw["id"],
        list_id=list_id,
        title=raw.get("title", ""),
        notes=raw.get("notes", ""),
        # Google stores due dates as midnight UTC; only the date part is meaningful.
        due=date.fromisoformat(due[:10]) if due else None,
        completed=raw.get("status") == "completed",
        completed_at=datetime.fromisoformat(completed.replace("Z", "+00:00")) if completed else None,
    )


class RestGoogle:
    def __init__(self, token: TokenProvider, http: httpx.AsyncClient) -> None:
        self._token = token
        self._http = http
        self._limit = asyncio.Semaphore(CONCURRENCY)
        self._profile: Profile | None = None
        self._contacts_warmed = False

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {await self._token()}"}
        async with self._limit:
            try:
                response = await self._http.request(method, url, headers=headers, timeout=20, **kwargs)
            except httpx.HTTPError as error:
                raise GoogleError(f"Could not reach Google: {type(error).__name__}") from error
        if response.status_code < 300:
            return response.json() if response.content else {}
        message = ""
        with contextlib.suppress(ValueError, AttributeError):
            message = response.json().get("error", {}).get("message", "")
        if response.status_code == 401:
            raise GoogleError("Google rejected Meridian's access", status=401, reconnect=True)
        if response.status_code == 403 and "insufficient" in message.lower():
            raise GoogleError("Meridian lacks a Google permission it needs", status=403, reconnect=True)
        if response.status_code in (404, 410):
            raise NotFoundError("That item")
        if response.status_code == 409:
            raise ConflictError("That item")
        if response.status_code == 429:
            raise GoogleError("Google is rate limiting requests; try again in a minute", status=429)
        raise GoogleError(f"{response.status_code} {message}".strip(), status=response.status_code)

    def clock(self) -> datetime:
        return datetime.now(UTC)

    async def profile(self) -> Profile:
        if self._profile is None:
            gmail, tz = await asyncio.gather(
                self._request("GET", f"{GMAIL}/profile"),
                self._request("GET", f"{CALENDAR}/users/me/settings/timezone"),
            )
            self._profile = Profile(email=gmail["emailAddress"], timezone=tz.get("value", "UTC"))
        return self._profile

    # Gmail ---------------------------------------------------------------------------------

    async def search_messages(self, query: str, max_results: int = 10) -> list[MessageSummary]:
        listing = await self._request(
            "GET", f"{GMAIL}/messages", params={"q": query, "maxResults": max_results}
        )
        ids = [m["id"] for m in listing.get("messages", [])]
        params = [("format", "metadata"), *(("metadataHeaders", h) for h in METADATA_HEADERS)]
        raws = await asyncio.gather(
            *(self._request("GET", f"{GMAIL}/messages/{i}", params=params) for i in ids)
        )
        return [_summary(raw) for raw in raws]

    async def get_thread(self, thread_id: str) -> Thread:
        raw = await self._request("GET", f"{GMAIL}/threads/{thread_id}", params={"format": "full"})
        messages = []
        for m in raw.get("messages", []):
            summary = _summary(m)
            headers = _headers(m.get("payload", {}))
            messages.append(
                Message(
                    **summary.model_dump(),
                    body=body_text(m.get("payload", {})),
                    rfc822_message_id=headers.get("message-id", ""),
                )
            )
        if not messages:
            raise NotFoundError(f"Thread {thread_id}")
        return Thread(id=thread_id, subject=messages[0].subject, messages=messages)

    async def send_message(self, message: OutgoingMessage) -> SentMessage:
        me = await self.profile()
        body: dict[str, Any] = {"raw": to_raw(build_mime(message, sender=me.email, sender_name=me.name))}
        if message.thread_id:
            body["threadId"] = message.thread_id
        sent = await self._request("POST", f"{GMAIL}/messages/send", json=body)
        return SentMessage(id=sent["id"], thread_id=sent["threadId"], rfc822_message_id=message.message_id)

    async def find_sent(self, rfc822_message_id: str) -> SentMessage | None:
        query = f"in:sent rfc822msgid:{rfc822_message_id.strip('<>')}"
        listing = await self._request("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": 1})
        found = listing.get("messages", [])
        if not found:
            return None
        return SentMessage(
            id=found[0]["id"], thread_id=found[0]["threadId"], rfc822_message_id=rfc822_message_id
        )

    # Calendar ------------------------------------------------------------------------------

    async def list_events(self, start: datetime, end: datetime, query: str = "") -> list[Event]:
        params: dict[str, Any] = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 250,
        }
        if query:
            params["q"] = query
        raw = await self._request("GET", f"{CALENDAR}/calendars/primary/events", params=params)
        return [_event(e) for e in raw.get("items", []) if e.get("status") != "cancelled"]

    async def freebusy(
        self, start: datetime, end: datetime, emails: list[str]
    ) -> dict[str, list[BusyInterval]]:
        raw = await self._request(
            "POST",
            f"{CALENDAR}/freeBusy",
            json={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [{"id": e} for e in emails],
            },
        )
        calendars = raw.get("calendars", {})
        return {
            email: [
                BusyInterval(start=datetime.fromisoformat(b["start"]), end=datetime.fromisoformat(b["end"]))
                for b in calendars.get(email, {}).get("busy", [])
            ]
            for email in emails
        }

    async def get_event(self, event_id: str) -> Event:
        raw = await self._request("GET", f"{CALENDAR}/calendars/primary/events/{event_id}")
        if raw.get("status") == "cancelled":
            raise NotFoundError(f"Event {event_id}")
        return _event(raw)

    async def create_event(self, event: NewEvent, *, notify: bool = True) -> Event:
        body: dict[str, Any] = {
            "id": event.id,
            "summary": event.title,
            "description": event.description,
            "location": event.location,
            "start": {"dateTime": event.start.isoformat(), "timeZone": event.timezone},
            "end": {"dateTime": event.end.isoformat(), "timeZone": event.timezone},
            "attendees": [{"email": a} for a in event.attendees],
        }
        if event.add_meet:
            body["conferenceData"] = {
                "createRequest": {"requestId": event.id, "conferenceSolutionKey": {"type": "hangoutsMeet"}}
            }
        params = {"conferenceDataVersion": 1, "sendUpdates": "all" if notify else "none"}
        try:
            raw = await self._request(
                "POST", f"{CALENDAR}/calendars/primary/events", params=params, json=body
            )
        except ConflictError as error:
            raise ConflictError(f"Event {event.id}") from error
        return _event(raw)

    async def update_event(self, event_id: str, changes: EventChanges, *, notify: bool = True) -> Event:
        body: dict[str, Any] = {}
        if changes.title is not None:
            body["summary"] = changes.title
        if changes.description is not None:
            body["description"] = changes.description
        if changes.location is not None:
            body["location"] = changes.location
        for key in ("start", "end"):
            value = getattr(changes, key)
            if value is not None:
                body[key] = {"dateTime": value.isoformat()}
                if changes.timezone:
                    body[key]["timeZone"] = changes.timezone
        if changes.attendees is not None:
            body["attendees"] = [{"email": a} for a in changes.attendees]
        raw = await self._request(
            "PATCH",
            f"{CALENDAR}/calendars/primary/events/{event_id}",
            params={"sendUpdates": "all" if notify else "none"},
            json=body,
        )
        return _event(raw)

    async def cancel_event(self, event_id: str, *, notify: bool = True) -> None:
        await self._request(
            "DELETE",
            f"{CALENDAR}/calendars/primary/events/{event_id}",
            params={"sendUpdates": "all" if notify else "none"},
        )

    # People --------------------------------------------------------------------------------

    async def search_contacts(self, query: str, limit: int = 10) -> list[Contact]:
        if not self._contacts_warmed:
            # Google asks clients to send an empty query first to warm the search cache.
            await asyncio.gather(
                self._request(
                    "GET", f"{PEOPLE}/people:searchContacts", params={"query": "", "readMask": "names"}
                ),
                self._request(
                    "GET", f"{PEOPLE}/otherContacts:search", params={"query": "", "readMask": "names"}
                ),
            )
            self._contacts_warmed = True
        size = max(1, min(limit, 30))
        saved, other = await asyncio.gather(
            self._request(
                "GET",
                f"{PEOPLE}/people:searchContacts",
                params={
                    "query": query,
                    "pageSize": size,
                    "readMask": "names,emailAddresses,phoneNumbers,organizations",
                },
            ),
            self._request(
                "GET",
                f"{PEOPLE}/otherContacts:search",
                params={"query": query, "pageSize": size, "readMask": "names,emailAddresses,phoneNumbers"},
            ),
        )
        found = [_contact(r, "contacts") for r in saved.get("results", [])]
        found += [_contact(r, "other_contacts") for r in other.get("results", [])]
        return [c for c in found if c is not None][:limit]

    # Tasks ---------------------------------------------------------------------------------

    async def list_task_lists(self) -> list[TaskList]:
        raw = await self._request("GET", f"{TASKS}/users/@me/lists", params={"maxResults": 100})
        return [TaskList(id=t["id"], title=t.get("title", "")) for t in raw.get("items", [])]

    async def list_tasks(self, list_id: str | None = None, include_completed: bool = False) -> list[Task]:
        list_ids = [list_id] if list_id else [tl.id for tl in await self.list_task_lists()]
        params = {"showCompleted": str(include_completed).lower(), "showHidden": "false", "maxResults": 100}
        raws = await asyncio.gather(
            *(self._request("GET", f"{TASKS}/lists/{i}/tasks", params=params) for i in list_ids)
        )
        tasks = [_task(t, lid) for lid, raw in zip(list_ids, raws, strict=True) for t in raw.get("items", [])]
        tasks = [t for t in tasks if include_completed or not t.completed]
        return sorted(tasks, key=lambda t: (t.due is None, t.due or date.max, t.title))

    async def create_task(self, task: NewTask) -> Task:
        body: dict[str, Any] = {"title": task.title, "notes": task.notes}
        if task.due:
            body["due"] = f"{task.due.isoformat()}T00:00:00.000Z"
        raw = await self._request("POST", f"{TASKS}/lists/{task.list_id}/tasks", json=body)
        return _task(raw, task.list_id)

    async def set_task_completed(self, list_id: str, task_id: str, completed: bool) -> Task:
        body = {"status": "completed"} if completed else {"status": "needsAction", "completed": None}
        raw = await self._request("PATCH", f"{TASKS}/lists/{list_id}/tasks/{task_id}", json=body)
        return _task(raw, list_id)

    async def delete_task(self, list_id: str, task_id: str) -> None:
        await self._request("DELETE", f"{TASKS}/lists/{list_id}/tasks/{task_id}")
