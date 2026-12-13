"""OpenAI-compatible Chat Completions adapter: Ollama, vLLM, OpenRouter, Groq, Together, ...

These hosts implement the classic Chat Completions API with function tools. Small local models
are less reliable, so this adapter is defensive:

- ``<think>...</think>`` reasoning that some models emit inline is stripped from the answer.
- Tool-call arguments that are not valid JSON are surfaced as an error the caller can repair.
- Structured output uses ``response_format`` json_schema (Ollama and vLLM support it).
- For models marked ``tool_calling: weak``, tools are not passed as function tools at all: each turn
  is one schema-constrained JSON step that names a tool or replies (see ``llm/actions.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import openai

from meridian.llm import actions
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

KIND = "openai_compat"
THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
_STOP: dict[str, StopReason] = {"stop": "end", "tool_calls": "tool_calls", "length": "max_tokens"}


def to_api_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for message in messages:
        if message.role == "assistant":
            # null content is only valid alongside tool calls (Ollama rejects it otherwise).
            content = message.text or (None if message.tool_calls else "")
            entry: dict[str, Any] = {"role": "assistant", "content": content}
            if message.tool_calls:
                entry["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for c in message.tool_calls
                ]
            out.append(entry)
        else:
            out += [
                {"role": "tool", "tool_call_id": r.call_id, "content": r.content}
                for r in message.tool_results
            ]
            if message.text:
                out.append({"role": "user", "content": message.text})
    return out


def uses_actions(request: ChatRequest) -> bool:
    """Whether this call is made as a schema-constrained step (see ``llm/actions.py``): the model's
    tool calling is unreliable, and the call offers tools or continues a turn that used them."""
    if not request.constrained_actions or request.output_schema is not None:
        return False
    in_a_turn = any(
        m.tool_calls or m.tool_results or actions.NATIVE_KEY in m.native for m in request.messages
    )
    return bool(request.tools) or in_a_turn


def build_params(request: ChatRequest) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": request.model,
        "messages": to_api_messages(request.system, request.messages),
        "max_tokens": request.max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if uses_actions(request):
        closing = not (request.tool_required and request.tools)
        params["messages"] = actions.api_messages(
            request.system, request.messages, request.tools, closing=closing
        )
        params["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "Step", "schema": actions.step_schema(request.tools, closing=closing)},
        }
    elif request.tools:
        params["tools"] = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
            }
            for t in request.tools
        ]
    if request.output_schema:
        name, schema = request.output_schema
        params["response_format"] = {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}
    if request.extra_body:
        params["extra_body"] = dict(request.extra_body)
    return params


class _ThinkFilter:
    """Suppresses <think>...</think> spans from streamed deltas."""

    def __init__(self) -> None:
        self._buffer = ""
        self._inside = False

    def feed(self, text: str) -> str:
        self._buffer += text
        out: list[str] = []
        while self._buffer:
            if self._inside:
                end = self._buffer.find("</think>")
                if end < 0:
                    self._buffer = self._buffer[-len("</think>") :]
                    return "".join(out)
                self._buffer = self._buffer[end + len("</think>") :].lstrip()
                self._inside = False
            else:
                start = self._buffer.find("<think>")
                if start < 0:
                    # Hold back a possible partial "<think" tag at the end.
                    safe = len(self._buffer) - (len("<think>") - 1)
                    if safe <= 0:
                        return "".join(out)
                    out.append(self._buffer[:safe])
                    self._buffer = self._buffer[safe:]
                    return "".join(out)
                out.append(self._buffer[:start])
                self._buffer = self._buffer[start + len("<think>") :]
                self._inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._inside else self._buffer
        self._buffer = ""
        return rest


class OpenAICompatAdapter:
    kind = KIND

    def __init__(
        self,
        base_url: str = "",
        api_key: str = "unused",
        *,
        client: openai.AsyncOpenAI | None = None,
        timeout: float = 600.0,
    ) -> None:
        self._client = client or openai.AsyncOpenAI(
            base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        text_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        finish: str | None = None
        usage = Usage()
        think = _ThinkFilter()
        stepwise = uses_actions(request)
        reply = actions.ReplyStream()
        try:
            stream = await self._client.chat.completions.create(**build_params(request))
            async for chunk in stream:
                if chunk.usage:
                    usage = Usage(
                        input_tokens=chunk.usage.prompt_tokens, output_tokens=chunk.usage.completion_tokens
                    )
                for choice in chunk.choices:
                    delta = choice.delta
                    if delta.content:
                        visible = think.feed(delta.content)
                        if visible and stepwise:
                            shown = reply.feed(visible)
                            if shown:
                                yield TextDelta(shown)
                        elif visible:
                            text_parts.append(visible)
                            yield TextDelta(visible)
                    for tc in delta.tool_calls or []:
                        slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function and tc.function.name:
                            slot["name"] = tc.function.name
                        if tc.function and tc.function.arguments:
                            slot["arguments"] += tc.function.arguments
                    if choice.finish_reason:
                        finish = choice.finish_reason
        except openai.APIStatusError as error:
            retryable = error.status_code == 429 or error.status_code >= 500
            raise LLMError(
                f"Model host error {error.status_code}: {error.message}", retryable=retryable, provider=KIND
            ) from error
        except openai.APIConnectionError as error:
            raise LLMError(
                f"Could not reach the model host at {self._client.base_url}. Is it running?",
                retryable=True,
                provider=KIND,
            ) from error
        tail = think.flush()
        if tail and stepwise:
            shown = reply.feed(tail)
            if shown:
                yield TextDelta(shown)
        elif tail:
            text_parts.append(tail)
            yield TextDelta(tail)
        if stepwise:
            raw = THINK_RE.sub("", reply.raw).strip()
            try:
                step_text, step_calls, awaiting = actions.parse_step(raw, request.tools)
            except (ValueError, KeyError, TypeError):
                # Cut off before the step was complete (the reply limit): nothing usable came back.
                step_text, step_calls, raw, awaiting = "", [], "", False
            native: dict[str, Any] = {actions.NATIVE_KEY: raw} if raw else {}
            if awaiting:
                native[actions.AWAITING] = True
            yield Completed(
                ChatResponse(
                    model=request.model,
                    text=step_text,
                    tool_calls=step_calls,
                    stop_reason="tool_calls" if step_calls else _STOP.get(finish or "stop", "end"),
                    usage=usage,
                    message=Message(role="assistant", text=step_text, tool_calls=step_calls, native=native),
                )
            )
            return

        tool_calls: list[ToolCall] = []
        for index in sorted(calls):
            slot = calls[index]
            try:
                arguments = json.loads(slot["arguments"] or "{}")
            except json.JSONDecodeError as error:
                raise LLMError(
                    f"Model returned invalid JSON arguments for {slot['name']}", provider=KIND
                ) from error
            tool_calls.append(
                ToolCall(id=slot["id"] or f"call_{index}", name=slot["name"], arguments=arguments)
            )
        text = THINK_RE.sub("", "".join(text_parts)).strip()
        stop: StopReason = "tool_calls" if tool_calls else _STOP.get(finish or "stop", "end")
        yield Completed(
            ChatResponse(
                model=request.model,
                text=text,
                tool_calls=tool_calls,
                stop_reason=stop,
                usage=usage,
                message=Message(role="assistant", text=text, tool_calls=tool_calls),
            )
        )
