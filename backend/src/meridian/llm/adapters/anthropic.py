"""Anthropic Messages API adapter (official ``anthropic`` SDK).

- Streams every call (no request timeouts on long outputs) and builds the final message with
  the SDK's accumulator.
- Thinking is left at the model default (adaptive on current models); depth is controlled with
  ``output_config.effort``. ``temperature`` is never sent (rejected by current models).
- Prompt caching: a breakpoint on the system prompt (caches tools + system across calls) and
  top-level automatic caching (caches the growing history inside a tool loop).
- Strict tool use when a tool's schema allows it; structured output via ``output_config.format``.
- Server-side refusal fallbacks (``fallbacks: "default"``) on models configured for them.
- ``pause_turn`` (server tools such as web search hitting their iteration limit) is resumed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import anthropic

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
    ToolSpec,
    Usage,
)

KIND = "anthropic"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH_TOOL = {"type": "web_search_20260318", "name": "web_search"}
MAX_PAUSE_RESUMES = 3
_STOP: dict[str, StopReason] = {
    "end_turn": "end",
    "stop_sequence": "end",
    "tool_use": "tool_calls",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
}


def strict_compatible(schema: dict[str, Any]) -> bool:
    """Strict tool use needs closed objects; only enable it when the schema already is."""
    return schema.get("type") == "object" and schema.get("additionalProperties") is False


def tool_param(tool: ToolSpec) -> dict[str, Any]:
    param: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
    }
    if strict_compatible(tool.input_schema):
        param["strict"] = True
    return param


def echo_content(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Content to replay for an assistant turn.

    Blocks are passed back unchanged (thinking included), except after a mid-output refusal
    fallback: thinking, tool_use and other model-internal blocks before the last ``fallback``
    block are omitted, while the fallback block itself stays in place.
    """
    boundary = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    if boundary < 0:
        return blocks
    keep_before = {"text", "fallback", "server_tool_use", "web_search_tool_result"}
    return [b for i, b in enumerate(blocks) if i >= boundary or b.get("type") in keep_before]


def to_api_messages(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "assistant":
            if KIND in message.native:
                content = echo_content(message.native[KIND])
            else:
                content = []
                if message.text:
                    content.append({"type": "text", "text": message.text})
                content += [
                    {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                    for c in message.tool_calls
                ]
            out.append({"role": "assistant", "content": content})
        else:
            blocks: list[dict[str, Any]] = [
                {
                    "type": "tool_result",
                    "tool_use_id": r.call_id,
                    "content": r.content,
                    "is_error": r.is_error,
                }
                for r in message.tool_results
            ]
            if message.text:
                blocks.append({"type": "text", "text": message.text})
            out.append({"role": "user", "content": blocks if message.tool_results else message.text})
    return out


def build_params(request: ChatRequest, *, fallbacks: str | None) -> dict[str, Any]:
    tools = [tool_param(t) for t in request.tools]
    if request.web_search:
        tools.append(dict(WEB_SEARCH_TOOL))
    output_config: dict[str, Any] = {}
    if request.effort:
        output_config["effort"] = request.effort
    if request.output_schema:
        _name, schema = request.output_schema
        output_config["format"] = {"type": "json_schema", "schema": schema}
    params: dict[str, Any] = {
        "model": request.model,
        "max_tokens": request.max_tokens,
        "system": [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
        "messages": to_api_messages(request.messages),
        "cache_control": {"type": "ephemeral"},
    }
    if tools:
        params["tools"] = tools
    if output_config:
        params["output_config"] = output_config
    if fallbacks:
        params["betas"] = [FALLBACK_BETA]
        params["fallbacks"] = fallbacks
    return params


def _usage(raw: Any) -> Usage:
    return Usage(
        input_tokens=raw.input_tokens or 0,
        output_tokens=raw.output_tokens or 0,
        cache_read_tokens=getattr(raw, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(raw, "cache_creation_input_tokens", 0) or 0,
    )


def to_response(final: Any, requested_model: str, usage: Usage) -> ChatResponse:
    blocks = [b.to_dict() for b in final.content]
    text = "".join(b.text for b in final.content if b.type == "text")
    calls = [
        ToolCall(id=b.id, name=b.name, arguments=dict(b.input)) for b in final.content if b.type == "tool_use"
    ]
    stop = _STOP.get(final.stop_reason or "end_turn", "end")
    return ChatResponse(
        model=requested_model,
        text=text,
        tool_calls=calls,
        stop_reason=stop,
        usage=usage,
        message=Message(role="assistant", text=text, tool_calls=calls, native={KIND: blocks}),
        served_by=final.model if final.model != requested_model else None,
    )


class AnthropicAdapter:
    kind = KIND

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: anthropic.AsyncAnthropic | None = None,
        fallback_models: frozenset[str] = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"}),
        timeout: float = 300.0,
    ) -> None:
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self._fallback_models = fallback_models

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        fallbacks = "default" if request.model in self._fallback_models else None
        params = build_params(request, fallbacks=fallbacks)
        usage = Usage()
        try:
            for _ in range(MAX_PAUSE_RESUMES + 1):
                async with self._client.beta.messages.stream(**params) as stream:
                    async for event in stream:
                        if event.type == "text":
                            yield TextDelta(event.text)
                    final = await stream.get_final_message()
                usage = usage + _usage(final.usage)
                if final.stop_reason != "pause_turn":
                    break
                # A server tool paused the turn: append the partial turn and continue it.
                params["messages"] = [
                    *params["messages"],
                    {"role": "assistant", "content": [b.to_dict() for b in final.content]},
                ]
            else:
                raise LLMError("Model kept pausing; giving up", provider=KIND)
        except anthropic.APIStatusError as error:
            retryable = error.status_code == 429 or error.status_code >= 500
            raise LLMError(
                f"Anthropic API error {error.status_code}: {error.message}",
                retryable=retryable,
                provider=KIND,
            ) from error
        except anthropic.APIConnectionError as error:
            raise LLMError(
                f"Could not reach the Anthropic API: {error}", retryable=True, provider=KIND
            ) from error
        yield Completed(to_response(final, request.model, usage))
