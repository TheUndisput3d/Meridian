"""The interface every Google backend implements: the real REST client and FakeGoogle."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from meridian.google.models import (
    BusyInterval,
    Contact,
    Event,
    EventChanges,
    MessageSummary,
    NewEvent,
    NewTask,
    OutgoingMessage,
    Profile,
    SentMessage,
    Task,
    TaskList,
    Thread,
)


class GoogleClient(Protocol):
    async def profile(self) -> Profile: ...

    def clock(self) -> datetime:
        """The current time in this account's world (real time, or the simulated time in demo mode)."""
        ...

    # Gmail ---------------------------------------------------------------------------------
    async def search_messages(self, query: str, max_results: int = 10) -> list[MessageSummary]:
        """Gmail search syntax (from:, to:, subject:, is:unread, newer_than:7d, label:, free text)."""
        ...

    async def get_thread(self, thread_id: str) -> Thread: ...

    async def send_message(self, message: OutgoingMessage) -> SentMessage: ...

    async def find_sent(self, rfc822_message_id: str) -> SentMessage | None:
        """A message this account sent with that Message-ID, if any (to reconcile unknown outcomes)."""
        ...

    # Calendar ------------------------------------------------------------------------------
    async def list_events(self, start: datetime, end: datetime, query: str = "") -> list[Event]: ...

    async def freebusy(
        self, start: datetime, end: datetime, emails: list[str]
    ) -> dict[str, list[BusyInterval]]:
        """Busy intervals per calendar; calendars that can't be read map to an empty list."""
        ...

    async def get_event(self, event_id: str) -> Event:
        """Raises NotFoundError if there is no such event (or it was cancelled)."""
        ...

    async def create_event(self, event: NewEvent, *, notify: bool = True) -> Event:
        """Raises ConflictError if an event with ``event.id`` exists. ``notify`` emails the guests."""
        ...

    async def update_event(self, event_id: str, changes: EventChanges, *, notify: bool = True) -> Event: ...

    async def cancel_event(self, event_id: str, *, notify: bool = True) -> None: ...

    # People --------------------------------------------------------------------------------
    async def search_contacts(self, query: str, limit: int = 10) -> list[Contact]:
        """Saved contacts and "other contacts" whose name or email matches."""
        ...

    # Tasks ---------------------------------------------------------------------------------
    async def list_task_lists(self) -> list[TaskList]: ...

    async def list_tasks(self, list_id: str | None = None, include_completed: bool = False) -> list[Task]:
        """Tasks in one list, or across all lists when ``list_id`` is None."""
        ...

    async def create_task(self, task: NewTask) -> Task: ...

    async def set_task_completed(self, list_id: str, task_id: str, completed: bool) -> Task: ...

    async def delete_task(self, list_id: str, task_id: str) -> None: ...
