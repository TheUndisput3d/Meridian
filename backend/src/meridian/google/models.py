"""Provider-neutral shapes for Google data. MCP tools return these as structured output."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class Person(BaseModel):
    name: str = ""
    email: str

    def __str__(self) -> str:
        return f"{self.name} <{self.email}>" if self.name else self.email


class MessageSummary(BaseModel):
    id: str
    thread_id: str
    sender: Person
    to: list[Person] = Field(default_factory=list)
    cc: list[Person] = Field(default_factory=list)
    subject: str = ""
    snippet: str = ""
    date: datetime
    labels: list[str] = Field(default_factory=list)
    unread: bool = False


class Message(MessageSummary):
    body: str = ""
    rfc822_message_id: str = ""


class Thread(BaseModel):
    id: str
    subject: str
    messages: list[Message]


class Attendee(BaseModel):
    email: str
    name: str = ""
    response: Literal["needsAction", "accepted", "declined", "tentative"] = "needsAction"
    optional: bool = False
    organizer: bool = False
    is_self: bool = False


class Event(BaseModel):
    id: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""
    description: str = ""
    attendees: list[Attendee] = Field(default_factory=list)
    meet_link: str | None = None
    html_link: str = ""
    status: Literal["confirmed", "tentative", "cancelled"] = "confirmed"


class BusyInterval(BaseModel):
    start: datetime
    end: datetime


class Contact(BaseModel):
    name: str
    emails: list[str]
    phones: list[str] = Field(default_factory=list)
    organization: str = ""
    # Where the contact came from: saved contacts, Google's "other contacts", or recent mail.
    source: Literal["contacts", "other_contacts", "mail"] = "contacts"


class TaskList(BaseModel):
    id: str
    title: str


class Task(BaseModel):
    id: str
    list_id: str
    title: str
    notes: str = ""
    due: date | None = None
    completed: bool = False
    completed_at: datetime | None = None


class Profile(BaseModel):
    email: str
    name: str = ""
    timezone: str = "UTC"


# Writes ------------------------------------------------------------------------------------


class OutgoingMessage(BaseModel):
    """An email to send. ``message_id`` is chosen by Meridian (derived from the proposal) so a send can be
    found again after a timeout, and never sent twice."""

    message_id: str  # RFC 822 Message-ID, with angle brackets
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    subject: str
    body: str
    # Replies: the Gmail thread and the RFC 822 ids of the message being answered.
    thread_id: str | None = None
    in_reply_to: str = ""
    references: str = ""


class SentMessage(BaseModel):
    id: str
    thread_id: str
    rfc822_message_id: str


class NewEvent(BaseModel):
    """An event to create. ``id`` is chosen by Meridian (base32hex) so a retried insert is detected."""

    id: str
    title: str
    start: datetime
    end: datetime
    timezone: str
    attendees: list[str] = Field(default_factory=list)
    description: str = ""
    location: str = ""
    add_meet: bool = True


class EventChanges(BaseModel):
    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    timezone: str | None = None
    description: str | None = None
    location: str | None = None
    attendees: list[str] | None = None


class NewTask(BaseModel):
    list_id: str
    title: str
    notes: str = ""
    due: date | None = None


class GoogleError(Exception):
    """A Google API call failed in a way the user or agent should hear about."""

    def __init__(self, message: str, *, status: int | None = None, reconnect: bool = False) -> None:
        super().__init__(message)
        self.status = status
        # The stored grant is no longer valid (revoked, expired testing-mode token): reconnect needed.
        self.reconnect = reconnect


class NotFoundError(GoogleError):
    def __init__(self, what: str) -> None:
        super().__init__(f"{what} was not found", status=404)


class ConflictError(GoogleError):
    """The resource already exists (e.g. an event id that was inserted before)."""

    def __init__(self, what: str) -> None:
        super().__init__(f"{what} already exists", status=409)
