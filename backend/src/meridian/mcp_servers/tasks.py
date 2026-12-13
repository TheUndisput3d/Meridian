"""meridian-tasks: read and manage the owner's Google Tasks."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from meridian.google.models import NewTask, NotFoundError, Task, TaskList
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.common import (
    PRIVATE_DESTRUCTIVE,
    PRIVATE_WRITE,
    READ_ONLY,
    GoogleSource,
    LocalDayOrBlank,
    google_errors,
)


class DeleteResult(BaseModel):
    status: str  # "deleted" or "already_deleted"
    task_id: str


class TaskListsResult(BaseModel):
    task_lists: list[TaskList]


class TaskView(BaseModel):
    """A task as a model reads it. The state is a word, not a flag: a small model read
    ``"completed": false`` as "completed"."""

    id: str
    list_id: str
    title: str
    notes: str = ""
    due: date | None = None
    status: Literal["open", "done"]
    done_at: datetime | None = None

    @classmethod
    def of(cls, task: Task) -> TaskView:
        return cls(
            id=task.id,
            list_id=task.list_id,
            title=task.title,
            notes=task.notes,
            due=task.due,
            status="done" if task.completed else "open",
            done_at=task.completed_at,
        )


class TasksResult(BaseModel):
    tasks: list[TaskView]


class TaskResult(BaseModel):
    task: TaskView


def build_tasks_server(google: GoogleSource, approvals: ApprovalVerifier | None = None) -> MCPServer:
    approvals = approvals or ApprovalVerifier(None)
    server = MCPServer(
        "meridian-tasks",
        title="Google Tasks",
        instructions="Read and manage the owner's Google Tasks. Changes here are private to the owner.",
    )

    @server.tool(annotations=READ_ONLY)
    async def list_task_lists() -> TaskListsResult:
        """The owner's task lists (id and title)."""
        async with google_errors():
            client = await google()
            return TaskListsResult(task_lists=await client.list_task_lists())

    @server.tool(annotations=READ_ONLY)
    async def list_tasks(
        list_id: str = "",
        include_completed: bool = False,
        due_after: LocalDayOrBlank = "",
        due_before: LocalDayOrBlank = "",
    ) -> TasksResult:
        """Tasks sorted by due date, each with its status: "open" (still to do) or "done". Leave list_id
        empty to see every list. Done tasks are left out unless include_completed is true.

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
        return TasksResult(tasks=[TaskView.of(t) for t in tasks])

    @server.tool(annotations=PRIVATE_WRITE)
    async def create_task(
        title: str, notes: str = "", due: LocalDayOrBlank = "", list_id: str = ""
    ) -> TaskResult:
        """Add a task for the owner. due: optional ISO date like 2026-12-12. list_id: empty for the
        owner's first (default) list. The owner can undo it from the activity log."""
        title = title.strip()
        if not title:
            raise ToolError("A task needs a title.")
        try:
            due_date = date.fromisoformat(due) if due else None
        except ValueError as error:
            raise ToolError("due must be an ISO date like 2026-12-12.") from error
        async with google_errors():
            client = await google()
            if not list_id:
                lists = await client.list_task_lists()
                if not lists:
                    raise ToolError("The owner has no task lists.")
                list_id = lists[0].id
            task = await client.create_task(
                NewTask(list_id=list_id, title=title[:1024], notes=notes, due=due_date)
            )
        return TaskResult(task=TaskView.of(task))

    @server.tool(annotations=PRIVATE_WRITE)
    async def complete_task(task_id: str, list_id: str, completed: bool = True) -> TaskResult:
        """Tick a task off: its status becomes "done" (or "open" again with completed=false). Ids come
        from list_tasks."""
        async with google_errors():
            client = await google()
            task = await client.set_task_completed(list_id, task_id, completed)
        return TaskResult(task=TaskView.of(task))

    @server.tool(annotations=PRIVATE_DESTRUCTIVE)
    async def delete_task(task_id: str, list_id: str, approval_token: str = "") -> DeleteResult:
        """Delete a task permanently. Needs the owner's approval. Prefer complete_task for finished
        work; delete only when the owner asks to remove a task. Ids come from list_tasks."""
        approvals.check(
            "tasks", "delete_task", {"task_id": task_id, "list_id": list_id, "approval_token": approval_token}
        )
        async with google_errors():
            client = await google()
            try:
                await client.delete_task(list_id, task_id)
            except NotFoundError:
                return DeleteResult(status="already_deleted", task_id=task_id)
        return DeleteResult(status="deleted", task_id=task_id)

    return server
