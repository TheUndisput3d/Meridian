"""meridian-tasks: read the owner's Google Tasks."""

from __future__ import annotations

from datetime import date

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from meridian.google.models import Task, TaskList
from meridian.mcp_servers.common import READ_ONLY, GoogleSource, google_errors


class TaskListsResult(BaseModel):
    task_lists: list[TaskList]


class TasksResult(BaseModel):
    tasks: list[Task]


def build_tasks_server(google: GoogleSource) -> MCPServer:
    server = MCPServer("meridian-tasks", title="Google Tasks", instructions="Read the owner's Google Tasks.")

    @server.tool(annotations=READ_ONLY)
    async def list_task_lists() -> TaskListsResult:
        """The owner's task lists (id and title)."""
        async with google_errors():
            client = await google()
            return TaskListsResult(task_lists=await client.list_task_lists())

    @server.tool(annotations=READ_ONLY)
    async def list_tasks(
        list_id: str = "", include_completed: bool = False, due_after: str = "", due_before: str = ""
    ) -> TasksResult:
        """Tasks sorted by due date. Leave list_id empty to see every list.

        due_after / due_before: optional ISO dates (inclusive) to keep only tasks due in that window,
        e.g. due_after="2026-12-07", due_before="2026-12-13" for one week. Tasks without a due date are
        left out when either is set.
        """
        try:
            after = date.fromisoformat(due_after) if due_after else None
            before = date.fromisoformat(due_before) if due_before else None
        except ValueError as error:
            raise ToolError("due_after and due_before must be ISO dates like 2026-12-07.") from error
        async with google_errors():
            client = await google()
            tasks = await client.list_tasks(list_id or None, include_completed)
        if after or before:
            tasks = [
                t
                for t in tasks
                if t.due is not None
                and (after is None or t.due >= after)
                and (before is None or t.due <= before)
            ]
        return TasksResult(tasks=tasks)

    return server
