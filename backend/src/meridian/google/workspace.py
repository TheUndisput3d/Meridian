"""Read-only views of the owner's Gmail, Calendar and Tasks for the web UI, served through the MCP hub."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from meridian.api.deps import AppSettings, CurrentUser
from meridian.core.errors import AppError
from meridian.mcp_host.hub_client import HubCallError, HubClient
from meridian.mcp_servers.calendar import EventsResult
from meridian.mcp_servers.gmail import SearchResult, ThreadView
from meridian.mcp_servers.tasks import TasksResult

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


async def _call(
    request: Request, settings: AppSettings, server: str, tool: str, args: dict[str, Any]
) -> dict[str, Any]:
    if settings.google_mode == "real" and not await request.app.state.google_vault.is_connected():
        raise AppError(
            409, "Google is not connected", "Connect Google in Settings → Connections.", reconnect=True
        )
    hub: HubClient = request.app.state.hub_client
    try:
        return await hub.call(server, tool, args)
    except HubCallError as error:
        if error.reconnect:
            raise AppError(409, "Google needs to be reconnected", str(error), reconnect=True) from error
        raise AppError(503 if error.unreachable else 502, "Google request failed", str(error)) from error


@router.get("/inbox", response_model=SearchResult)
async def inbox(
    request: Request,
    _: CurrentUser,
    settings: AppSettings,
    q: Annotated[str, Query(max_length=300)] = "in:inbox",
    limit: Annotated[int, Query(ge=1, le=25)] = 25,
) -> Any:
    return await _call(
        request, settings, "gmail", "search_messages", {"query": q or "in:inbox", "max_results": limit}
    )


@router.get("/threads/{thread_id}", response_model=ThreadView)
async def thread(request: Request, _: CurrentUser, settings: AppSettings, thread_id: str) -> Any:
    return await _call(request, settings, "gmail", "get_thread", {"thread_id": thread_id})


@router.get("/events", response_model=EventsResult)
async def events(
    request: Request,
    _: CurrentUser,
    settings: AppSettings,
    start: date | None = None,
    end: date | None = None,
) -> Any:
    start = start or date.today()
    end = end or start + timedelta(days=6)
    if end < start or (end - start).days > 61:
        raise AppError(422, "Choose a range of at most 62 days")
    return await _call(
        request, settings, "calendar", "list_events", {"start": start.isoformat(), "end": end.isoformat()}
    )


@router.get("/tasks", response_model=TasksResult)
async def tasks(
    request: Request, _: CurrentUser, settings: AppSettings, include_completed: bool = False
) -> Any:
    return await _call(request, settings, "tasks", "list_tasks", {"include_completed": include_completed})
