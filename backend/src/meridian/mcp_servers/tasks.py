"""meridian-tasks: read the owner's Google Tasks."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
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
    async def list_tasks(list_id: str = "", include_completed: bool = False) -> TasksResult:
        """Tasks sorted by due date. Leave list_id empty to see every list."""
        async with google_errors():
            client = await google()
            return TasksResult(tasks=await client.list_tasks(list_id or None, include_completed))

    return server
