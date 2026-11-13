from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from meridian.llm.types import ChatRequest, ChatResponse, Completed, LLMError, StreamEvent


class Adapter(Protocol):
    """Streams one model call. The last event is always :class:`Completed`."""

    kind: str

    def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]: ...


async def complete(adapter: Adapter, request: ChatRequest) -> ChatResponse:
    """Run a call to completion, discarding text deltas."""
    async for event in adapter.stream(request):
        if isinstance(event, Completed):
            return event.response
    raise LLMError("Stream ended without a final response", provider=adapter.kind)
