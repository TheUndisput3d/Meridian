"""OpenAI Responses API adapter (official ``openai`` SDK).

The Responses API is the one OpenAI requires for tool calling on its GPT-6 models.

- Stateless: ``store=False``, with encrypted reasoning included and replayed verbatim, so no
  conversation state is kept on OpenAI's side.
- Strict function tools when the schema is closed; structured output via ``text.format``.
- ``reasoning.effort`` carries the role's effort; parallel tool calls are allowed.
- The built-in ``web_search`` tool when the request asks for web search.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import openai

from meridian.llm.adapters.anthropic import strict_compatible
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

KIND = "openai_responses"
TERMINAL_EVENTS = frozenset({"response.completed", "response.incomplete", "response.failed"})


def tool_param(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.input_schema,
        "strict": strict_compatible(tool.input_schema),
    }


def to_input_items(messages: list[Message]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "assistant":
            if KIND in message.native:
                items.extend(message.native[KIND])
                continue
            if message.text:
                items.append({"role": "assistant", "content": message.text})
            items += [
                {
                    "type": "function_call",
                    "call_id": c.id,
                    "name": c.name,
                    "arguments": json.dumps(c.arguments),
                }
                for c in message.tool_calls
            ]
        else:
            items += [
                {"type": "function_call_output", "call_id": r.call_id, "output": r.content}
                for r in message.tool_results
            ]
            if message.text:
                items.append({"role": "user", "content": message.text})
    return items


def build_params(request: ChatRequest) -> dict[str, Any]:
    tools = [tool_param(t) for t in request.tools]
    if request.web_search:
        tools.append({"type": "web_search"})
    params: dict[str, Any] = {
        "model": request.model,
        "instructions": request.system,
        "input": to_input_items(request.messages),
        "max_output_tokens": request.max_tokens,
        "store": False,
        "include": ["reasoning.encrypted_content"],
    }
    if tools:
        params["tools"] = tools
        params["parallel_tool_calls"] = True
    if request.effort:
        params["reasoning"] = {"effort": request.effort}
    if request.output_schema:
        name, schema = request.output_schema
        params["text"] = {
            "format": {
                "type": "json_schema",
                "name": name,
                "schema": schema,
                "strict": strict_compatible(schema),
            }
        }
    return params


def to_response(final: Any, requested_model: str) -> ChatResponse:
    text_parts: list[str] = []
    refused = False
    calls: list[ToolCall] = []
    for item in final.output:
        if item.type == "message":
            for part in item.content:
                if part.type == "output_text":
                    text_parts.append(part.text)
                elif part.type == "refusal":
                    refused = True
        elif item.type == "function_call":
            try:
                arguments = json.loads(item.arguments or "{}")
            except json.JSONDecodeError as error:
                raise LLMError(
                    f"Model returned invalid tool arguments for {item.name}", provider=KIND
                ) from error
            calls.append(ToolCall(id=item.call_id, name=item.name, arguments=arguments))
    stop: StopReason
    if refused:
        stop = "refusal"
    elif (
        final.status == "incomplete"
        and getattr(final.incomplete_details, "reason", None) == "max_output_tokens"
    ):
        stop = "max_tokens"
    elif calls:
        stop = "tool_calls"
    else:
        stop = "end"
    raw = final.usage
    cached = getattr(getattr(raw, "input_tokens_details", None), "cached_tokens", 0) or 0 if raw else 0
    usage = (
        Usage(
            input_tokens=raw.input_tokens - cached, output_tokens=raw.output_tokens, cache_read_tokens=cached
        )
        if raw
        else Usage()
    )
    native = [item.model_dump(mode="json", by_alias=True, exclude_none=True) for item in final.output]
    text = "".join(text_parts)
    return ChatResponse(
        model=requested_model,
        text=text,
        tool_calls=calls,
        stop_reason=stop,
        usage=usage,
        message=Message(role="assistant", text=text, tool_calls=calls, native={KIND: native}),
    )


class OpenAIResponsesAdapter:
    kind = KIND

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        client: openai.AsyncOpenAI | None = None,
        timeout: float = 300.0,
    ) -> None:
        self._client = client or openai.AsyncOpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout, max_retries=2
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        final: Any = None
        try:
            async with self._client.responses.stream(**build_params(request)) as stream:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        yield TextDelta(event.delta)
                    elif event.type in TERMINAL_EVENTS:
                        # Taken from the event itself: the SDK's get_final_response() only
                        # accepts response.completed, but truncation ends with response.incomplete.
                        final = getattr(event, "response", None)
        except openai.APIStatusError as error:
            retryable = error.status_code == 429 or error.status_code >= 500
            raise LLMError(
                f"OpenAI API error {error.status_code}: {error.message}", retryable=retryable, provider=KIND
            ) from error
        except openai.APIConnectionError as error:
            raise LLMError(
                f"Could not reach the OpenAI API: {error}", retryable=True, provider=KIND
            ) from error
        if final is None:
            raise LLMError("OpenAI stream ended without a final response", retryable=True, provider=KIND)
        if final.status == "failed":
            message = getattr(final.error, "message", "unknown error")
            raise LLMError(f"OpenAI response failed: {message}", provider=KIND)
        yield Completed(to_response(final, request.model))
