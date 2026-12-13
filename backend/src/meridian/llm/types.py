"""Provider-neutral request/response types.

Agents speak only these types. Adapters translate them to and from each provider's API.
Assistant turns keep the provider's native content (``native``) so that thinking/reasoning
items can be replayed unchanged to the same provider, as both Anthropic and OpenAI require.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Role = Literal["orchestrator", "specialist", "reviewer"]
Effort = Literal["low", "medium", "high"]
StopReason = Literal["end", "tool_calls", "max_tokens", "refusal"]


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call. ``input_schema`` is a JSON Schema object."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Message:
    """One conversation turn.

    - ``user``: ``text`` and/or ``tool_results`` (results of the previous assistant tool calls).
    - ``assistant``: ``text`` and/or ``tool_calls``; ``native`` holds the provider's raw output
      keyed by provider kind, used verbatim when replaying to that same provider.
    """

    role: Literal["user", "assistant"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    native: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def user(text: str) -> Message:
        return Message(role="user", text=text)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass
class ChatRequest:
    model: str
    system: str
    messages: list[Message]
    tools: list[ToolSpec] = field(default_factory=list)
    # When set, the final answer must be JSON matching this schema (name, schema).
    output_schema: tuple[str, dict[str, Any]] | None = None
    max_tokens: int = 4096
    effort: Effort | None = None
    web_search: bool = False
    # Provider-specific request fields from the model catalogue (OpenAI-compatible hosts only).
    extra_body: dict[str, Any] = field(default_factory=dict)
    # Ask for tool calls through schema-constrained output (see llm/actions.py). Set by the gateway
    # for models whose own tool calling is unreliable; only OpenAI-compatible hosts honour it.
    constrained_actions: bool = False
    # The answer must be a tool call (a router that only chooses). Honoured by constrained steps,
    # which then offer no closing reply; elsewhere a plain-text answer is still possible.
    tool_required: bool = False


@dataclass
class ChatResponse:
    model: str
    text: str
    tool_calls: list[ToolCall]
    stop_reason: StopReason
    usage: Usage
    message: Message  # the assistant turn, ready to append to the history
    served_by: str | None = None  # set when a refusal fallback served the request

    def json(self) -> Any:
        import json

        return json.loads(self.text)


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class Completed:
    response: ChatResponse


StreamEvent = TextDelta | Completed


class LLMError(Exception):
    """A provider call failed in a way the caller should surface (after SDK retries)."""

    def __init__(self, message: str, *, retryable: bool = False, provider: str | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.provider = provider
