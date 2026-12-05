"""The tool interface agents use. The MCP host implements it; tests use in-memory tool boxes."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from meridian.llm.types import ToolSpec


@dataclass(frozen=True)
class RunScope:
    """Which run a tool box serves (tools that create proposals need to know)."""

    run_id: uuid.UUID
    conversation_id: uuid.UUID
    emit: Callable[[str, dict[str, Any]], Awaitable[None]]
    # Reviews a proposal before it is saved: (Proposal, NewProposal) -> list of ReviewFlag.
    review: Callable[[Any, Any], Awaitable[list[Any]]] | None = None


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool = False


class ToolBox(Protocol):
    async def tools_for(self, agent: str) -> list[ToolSpec]: ...

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome: ...


class NoTools:
    """No integrations connected yet."""

    async def tools_for(self, agent: str) -> list[ToolSpec]:
        return []

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(f"Unknown tool {name}", is_error=True)


ToolFn = Callable[[dict[str, Any]], Awaitable[str]]


class StaticToolBox:
    """Tools defined in code, per agent. Used by tests and demos."""

    def __init__(self, tools: dict[str, list[tuple[ToolSpec, ToolFn]]]) -> None:
        self._tools = tools
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def tools_for(self, agent: str) -> list[ToolSpec]:
        return [spec for spec, _ in self._tools.get(agent, [])]

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        self.calls.append((agent, name, arguments))
        for spec, fn in self._tools.get(agent, []):
            if spec.name == name:
                try:
                    return ToolOutcome(await fn(arguments))
                except Exception as error:
                    return ToolOutcome(f"{type(error).__name__}: {error}", is_error=True)
        return ToolOutcome(f"Tool {name} is not available to the {agent} agent", is_error=True)
