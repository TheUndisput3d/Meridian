"""The interface every Google backend implements: the real REST client and FakeGoogle."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from meridian.google.models import (
    BusyInterval,
    Contact,
    Event,
    MessageSummary,
    Profile,
    Task,
    TaskList,
    Thread,
)


class GoogleClient(Protocol):
    async def profile(self) -> Profile: ...

    # Gmail ---------------------------------------------------------------------------------
    async def search_messages(self, query: str, max_results: int = 10) -> list[MessageSummary]:
        """Gmail search syntax (from:, to:, subject:, is:unread, newer_than:7d, label:, free text)."""
        ...

    async def get_thread(self, thread_id: str) -> Thread: ...

    # Calendar ------------------------------------------------------------------------------
    async def list_events(self, start: datetime, end: datetime, query: str = "") -> list[Event]: ...

    async def freebusy(
        self, start: datetime, end: datetime, emails: list[str]
    ) -> dict[str, list[BusyInterval]]:
        """Busy intervals per calendar; calendars that can't be read map to an empty list."""
        ...

    # People --------------------------------------------------------------------------------
    async def search_contacts(self, query: str, limit: int = 10) -> list[Contact]:
        """Saved contacts and "other contacts" whose name or email matches."""
        ...

    # Tasks ---------------------------------------------------------------------------------
    async def list_task_lists(self) -> list[TaskList]: ...

    async def list_tasks(self, list_id: str | None = None, include_completed: bool = False) -> list[Task]:
        """Tasks in one list, or across all lists when ``list_id`` is None."""
        ...
