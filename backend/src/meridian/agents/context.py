"""Everything a run's agents share: the model gateway, the event recorder, tools and limits."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from meridian.agents.limits import Limits
from meridian.agents.tools import ToolBox
from meridian.agents.transcript import MemoryTranscript, Transcript
from meridian.agents.window import TokenGauge, request_chars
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
    # The conversation: everything said and done so far. Every agent reads it and appends to it.
    transcript: Transcript = field(default_factory=MemoryTranscript)
    # The run (turn) being answered; new transcript entries belong to it.
    run: str = ""
    # The owner's message for this turn, as typed ("" when an event started the turn).
    request: str = ""
    # Characters-per-token estimate, corrected after every call by the server's own count.
    gauge: TokenGauge = field(default_factory=TokenGauge)
    # Per-agent model usage, for the message footer: agent -> {"model", "calls"}.
    agents_used: dict[str, dict[str, Any]] = field(default_factory=dict)
    check_cancelled: Callable[[], Awaitable[None]] | None = None
    # The specialists this installation has, by name; None means all of them. An agent that is
    # part of the installation and cannot work right now is still named to the router (see
    # ``runtime.roster``); one that is not part of it does not exist.
    agents: frozenset[str] | None = None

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
        self.gauge.observe(
            request_chars(request.system, request.messages, request.tools),
            response.usage.input_tokens + response.usage.cache_read_tokens,
        )
        used = self.agents_used.setdefault(agent, {"model": "", "calls": 0, "ms": 0})
        used["model"] = self.gateway.label_for(role, response)
        used["calls"] += 1
        used["ms"] += int((time.perf_counter() - started) * 1000)
        return response
