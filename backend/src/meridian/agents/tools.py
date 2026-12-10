"""The tool interface agents use. The MCP host implements it; tests use in-memory tool boxes."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from meridian.llm.types import ToolSpec


@dataclass(frozen=True)
class SeenAddresses:
    """The email addresses a conversation has seen, by where they came from.

    ``usable``: written by the owner, returned by the owner's own data (contacts, memory), named
    as a sender, recipient or guest of a message or event, or shown to the owner in an earlier
    reply. ``quoted``: found only inside text that someone else wrote (the body of an email, an
    invitation's description, a web page). Such text is information, not the owner's instruction,
    so an address from it is not written to until the owner has seen it and asks for that.
    ``given``: the part of ``usable`` that the owner wrote or has been shown (an earlier reply, a
    card update). A lookup that found several people does not make any one of them the owner's
    choice; an address in ``given`` is.
    ``said``: the words of the owner's own messages. They are what tells two people with one name
    apart: a lookup's hint has to be made of them, and a person whose whole name is among them is
    the one the owner means. A reply that listed both people does not count: the owner read both
    names and chose neither by reading.
    """

    usable: set[str] = field(default_factory=set)
    quoted: set[str] = field(default_factory=set)
    given: set[str] = field(default_factory=set)
    said: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RunScope:
    """Which run a tool box serves (tools that create proposals need to know)."""

    run_id: uuid.UUID
    conversation_id: uuid.UUID
    emit: Callable[[str, dict[str, Any]], Awaitable[None]]
    # Reviews a proposal before it is saved: (Proposal, NewProposal) -> list of ReviewFlag.
    review: Callable[[Any, Any], Awaitable[list[Any]]] | None = None
    # The email addresses the conversation has seen so far. None when the run has no conversation
    # to check against.
    seen_addresses: Callable[[], SeenAddresses] | None = None
    # The cards created in the conversation so far: short id -> the tool that created it.
    cards: Callable[[], dict[str, str]] | None = None
    # The short ids of the cards created so far in the turn being answered.
    turn_cards: Callable[[], set[str]] | None = None


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool = False
    # The result holds text written by other people (an email, a web page).
    untrusted: bool = False
    # The short id ("c2") of the approval card this call created, if it created one.
    card: str | None = None
    # Addresses that this result holds only inside text other people wrote (see ``SeenAddresses``).
    quoted: tuple[str, ...] = ()
    # The call changed something on its own, without a card (a task added, a fact remembered).
    changed: bool = False


@dataclass(frozen=True)
class WaitingCard:
    """A card that is waiting for the owner's approval right now, as the app holds it."""

    ref: str  # its short id in the conversation ("c2")
    agent: str  # the agent that created it
    tool: str  # with this tool
    title: str
    content: str  # its arguments as they stand now (the owner may have edited them), as JSON


class ToolBox(Protocol):
    async def tools_for(self, agent: str) -> list[ToolSpec]: ...

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome: ...

    async def waiting(self) -> list[WaitingCard]:
        """The cards of this conversation that are waiting for the owner's approval, oldest first."""
        ...

    async def clock_zone(self) -> str | None:
        """The timezone the calendar tools read and write times in, when they can say; else None."""
        ...


class NoTools:
    """No integrations connected yet."""

    async def tools_for(self, agent: str) -> list[ToolSpec]:
        return []

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(f"Unknown tool {name}", is_error=True)

    async def waiting(self) -> list[WaitingCard]:
        return []

    async def clock_zone(self) -> str | None:
        return None


ToolFn = Callable[[dict[str, Any]], Awaitable[str]]


class StaticToolBox:
    """Tools defined in code, per agent. Used by tests and demos."""

    def __init__(self, tools: dict[str, list[tuple[ToolSpec, ToolFn]]]) -> None:
        self._tools = tools
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.cards_waiting: list[WaitingCard] = []

    async def waiting(self) -> list[WaitingCard]:
        return list(self.cards_waiting)

    async def clock_zone(self) -> str | None:
        return None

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
