"""Everything a run's agents share: the model gateway, the event recorder, tools and limits."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from meridian.agents.limits import Limits
from meridian.agents.tools import ToolBox
from meridian.llm.gateway import Gateway
from meridian.llm.types import ChatRequest, ChatResponse, Completed, Role, TextDelta


class Recorder(Protocol):
    async def emit(self, type_: str, data: dict[str, Any] | None = None) -> None: ...

    async def text(self, delta: str, *, stream: str = "answer") -> None: ...

    async def flush(self) -> None: ...


@dataclass
class RunContext:
    gateway: Gateway
    recorder: Recorder
    tools: ToolBox
    limits: Limits
    now: datetime
    timezone: str = "UTC"
    # What Meridian remembers about the owner (profile, people, facts), for the agents' prompts.
    owner_note: str = ""
    working_hours: tuple[str, str] = ("09:00", "17:30")
    # The owner's message for this turn, as typed (without the time and owner notes).
    request: str = ""
    # Titles of the proposals made this run (filled in as they are created), so the final answer can
    # be told plainly what is waiting for approval, and that nothing else was sent or booked.
    proposals: list[str] = field(default_factory=list)
    # Per-agent model usage, for the message footer: agent -> {"model", "calls"}.
    agents_used: dict[str, dict[str, Any]] = field(default_factory=dict)
    check_cancelled: Callable[[], Awaitable[None]] | None = None

    async def call_model(
        self, agent: str, role: Role, request: ChatRequest, *, stream_to: str | None = None
    ) -> ChatResponse:
        """Call the model for ``agent``; optionally stream its text to the run's event stream."""
        if self.check_cancelled:
            await self.check_cancelled()
        started = time.perf_counter()
        response: ChatResponse | None = None
        async for event in self.gateway.stream(role, request):
            if isinstance(event, TextDelta) and stream_to:
                await self.recorder.text(event.text, stream=stream_to)
            elif isinstance(event, Completed):
                response = event.response
        if stream_to:
            await self.recorder.flush()
        assert response is not None
        used = self.agents_used.setdefault(agent, {"model": "", "calls": 0, "ms": 0})
        used["model"] = self.gateway.label_for(role, response)
        used["calls"] += 1
        used["ms"] += int((time.perf_counter() - started) * 1000)
        return response
