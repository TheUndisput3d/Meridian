"""Undo for changes Meridian made on its own (private writes), from the activity log.

Only changes that have an exact inverse are undoable: a created task is deleted, a completed task is
reopened (and the other way round). Emails and invites cannot be unsent, so they are never automatic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from meridian.actions.models import ActionLog


@dataclass(frozen=True)
class UndoCall:
    server: str
    tool: str
    arguments: dict[str, Any]
    title: str


def _task(detail: dict[str, Any]) -> dict[str, Any] | None:
    result = detail.get("result") or {}
    task = result.get("task") if isinstance(result, dict) else None
    return task if isinstance(task, dict) and task.get("id") and task.get("list_id") else None


def undo_call(entry: ActionLog) -> UndoCall | None:
    """The call that reverses this entry, or None if it cannot (or need not) be undone."""
    detail = entry.detail or {}
    if entry.approved or entry.outcome != "succeeded" or detail.get("undone"):
        return None
    task = _task(detail)
    if entry.server == "tasks" and task:
        ids = {"task_id": task["id"], "list_id": task["list_id"]}
        if entry.tool == "create_task":
            return UndoCall("tasks", "delete_task", ids, f"Removed task: {task.get('title', '')}")
        if entry.tool == "complete_task":
            completed = bool((detail.get("arguments") or {}).get("completed", True))
            label = "Reopened" if completed else "Completed again"
            return UndoCall(
                "tasks",
                "complete_task",
                ids | {"completed": not completed},
                f"{label}: {task.get('title', '')}",
            )
    return None
