"""Shared pieces for the first-party MCP servers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from meridian.google.client import GoogleClient
from meridian.google.mime import InvalidMessage
from meridian.google.models import GoogleError, NotFoundError

# Returns a Google client for the current call (the hub fetches a fresh access token per call).
GoogleSource = Callable[[], Awaitable[GoogleClient]]

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
# Changes only the owner sees and can undo (tasks, drafts, labels): run without confirmation.
PRIVATE_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
# Removes something private (deleting a task): needs the owner's approval, like outward actions.
PRIVATE_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
# Reaches other people (sends mail, invites guests). Idempotent thanks to proposal-derived ids.
OUTWARD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
# Changes or removes something other people rely on (moving or cancelling a meeting).
OUTWARD_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)


@asynccontextmanager
async def google_errors() -> AsyncIterator[None]:
    """Turn Google failures into tool errors the model can act on."""
    try:
        yield
    except NotFoundError as error:
        raise ToolError(f"{error}. Check the id, or search again.") from error
    except InvalidMessage as error:
        raise ToolError(str(error)) from error
    except GoogleError as error:
        if error.reconnect:
            raise ToolError(
                "Meridian's access to Google has expired or was revoked. Tell the owner to reconnect "
                "Google in Settings → Connections; do not retry."
            ) from error
        raise ToolError(f"Google API error: {error}") from error


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ToolError(f"Unknown timezone {name!r}; use an IANA name like Europe/London.") from error


def parse_when(value: str, tz: ZoneInfo, *, end: bool = False) -> datetime:
    """Parse an ISO date or datetime. Dates and naive times are in ``tz``; an end date is exclusive.

    "2026-12-10" as an end means the whole of that day, i.e. up to 2026-12-11T00:00.
    """
    text = value.strip()
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            if end:
                day += timedelta(days=1)
            return datetime.combine(day, time(), tzinfo=tz)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ToolError(
            f"Could not read {value!r} as a date or time. Use ISO 8601, e.g. 2026-12-10 or 2026-12-10T14:30."
        ) from error
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


def check_range(start: datetime, end: datetime, *, max_days: int) -> None:
    if end <= start:
        raise ToolError("The end must be after the start.")
    if end - start > timedelta(days=max_days):
        raise ToolError(f"That range is too long; ask for at most {max_days} days at a time.")
