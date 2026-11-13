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
