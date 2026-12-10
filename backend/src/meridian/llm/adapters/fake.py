"""A scripted model for tests, demo mode and CI evals. Never touches the network.

Each script step is either a fixed :class:`Step` or a function of the request that returns one,
so tests can assert on what the agent sent and respond conditionally.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from meridian.llm.types import (
    ChatRequest,
    ChatResponse,
    Completed,
    LLMError,
    Message,
    StopReason,
    StreamEvent,
    TextDelta,
    ToolCall,
    Usage,
)


@dataclass
class Step:
    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    json: Any = None  # convenience for structured output: serialised into text
    stop_reason: StopReason | None = None
    usage: Usage = field(default_factory=lambda: Usage(input_tokens=100, output_tokens=20))
    native: dict[str, Any] = field(default_factory=dict)  # what an adapter keeps on the message


ScriptItem = Step | Callable[[ChatRequest], Step]


class ScriptedLLM:
    kind = "fake"

    def __init__(self, script: list[ScriptItem] | None = None, *, chunk: int = 12) -> None:
        self._script: list[ScriptItem] = list(script or [])
        self.requests: list[ChatRequest] = []
        self._chunk = chunk
        self._ids = 0

    def push(self, *items: ScriptItem) -> None:
        self._script.extend(items)

    @property
    def remaining(self) -> int:
        return len(self._script)

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        if not self._script:
            raise LLMError("ScriptedLLM has no scripted response left", provider="fake")
        item = self._script.pop(0)
        step = item(request) if callable(item) else item
        text = json.dumps(step.json) if step.json is not None else step.text
        for i in range(0, len(text), self._chunk):
            yield TextDelta(text[i : i + self._chunk])
        calls = []
        for name, args in step.tool_calls:
            self._ids += 1
            calls.append(ToolCall(id=f"call_{self._ids}", name=name, arguments=args))
        stop: StopReason = step.stop_reason or ("tool_calls" if calls else "end")
        yield Completed(
            ChatResponse(
                model=request.model,
                text=text,
                tool_calls=calls,
                stop_reason=stop,
                usage=step.usage,
                message=Message(role="assistant", text=text, tool_calls=calls, native=dict(step.native)),
            )
        )
