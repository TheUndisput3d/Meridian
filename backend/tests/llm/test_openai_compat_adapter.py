"""Contract tests for the OpenAI-compatible (Ollama, vLLM, ...) Chat Completions adapter."""

from __future__ import annotations

import json

import httpx2
import openai
import pytest

from meridian.llm.adapters.base import complete
from meridian.llm.adapters.openai_compat import OpenAICompatAdapter, _ThinkFilter
from meridian.llm.types import ChatRequest, LLMError, Message, TextDelta, ToolCall, ToolResult, ToolSpec

TOOL = ToolSpec(
    "calendar__list_events", "List events.", {"type": "object", "properties": {"day": {"type": "string"}}}
)


def chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> dict:
    body: dict = {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk",
        "created": 1765000000,
        "model": "qwen3:4b-instruct-2507",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if delta is not None else [],
    }
    if usage:
        body["usage"] = usage
    return body


def sse(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    return "".join(lines).encode()


TOOL_CALL_STREAM = sse(
    [
        chunk({"role": "assistant", "content": ""}),
        chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_a",
                        "type": "function",
                        "function": {"name": "calendar__list_events", "arguments": '{"day": '},
                    }
                ]
            }
        ),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"2026-12-11"}'}}]}),
        chunk({}, finish="tool_calls"),
        chunk(None, usage={"prompt_tokens": 300, "completion_tokens": 25, "total_tokens": 325}),
    ]
)
THINKING_STREAM = sse(
    [
        chunk({"content": "<thi"}),
        chunk({"content": "nk>planning the reply</think>\n"}),
        chunk({"content": "Two meetings "}),
        chunk({"content": "tomorrow."}, finish="stop"),
    ]
)
BAD_ARGS_STREAM = sse(
    [
        chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "c",
                        "type": "function",
                        "function": {"name": "x", "arguments": "{not json"},
                    }
                ]
            }
        ),
        chunk({}, finish="tool_calls"),
    ]
)


class FakeHost:
    def __init__(self, *bodies: bytes | int) -> None:
        self.queue = list(bodies)
        self.requests: list[dict] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        item = self.queue.pop(0)
        if isinstance(item, int):
            return httpx2.Response(item, json={"error": {"message": "boom"}})
        return httpx2.Response(200, content=item, headers={"content-type": "text/event-stream"})

    def adapter(self) -> OpenAICompatAdapter:
        client = openai.AsyncOpenAI(
            base_url="http://ollama:11434/v1",
            api_key="unused",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
        )
        return OpenAICompatAdapter(client=client)


def request(**overrides) -> ChatRequest:
    base = {
        "model": "qwen3:4b-instruct-2507",
        "system": "sys",
        "messages": [Message.user("What's on tomorrow?")],
        "tools": [TOOL],
    }
    return ChatRequest(**(base | overrides))


async def test_accumulates_tool_call_arguments_across_chunks() -> None:
    host = FakeHost(TOOL_CALL_STREAM)
    response = await complete(host.adapter(), request())
    assert response.tool_calls == [ToolCall("call_a", "calendar__list_events", {"day": "2026-12-11"})]
    assert response.stop_reason == "tool_calls"
    assert response.usage.input_tokens == 300
    assert response.usage.output_tokens == 25


async def test_request_shape_and_history() -> None:
    host = FakeHost(TOOL_CALL_STREAM)
    history = [
        Message.user("What's on tomorrow?"),
        Message(role="assistant", tool_calls=[ToolCall("call_a", "calendar__list_events", {"day": "x"})]),
        Message(role="user", tool_results=[ToolResult("call_a", "[]")]),
    ]
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    await complete(host.adapter(), request(messages=history, output_schema=("Out", schema)))
    body = host.requests[0]
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"day": "x"}'
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "call_a", "content": "[]"}
    assert body["tools"][0]["function"]["name"] == "calendar__list_events"
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Out", "schema": schema},
    }
    assert body["stream_options"] == {"include_usage": True}


async def test_inline_thinking_is_stripped_from_stream_and_answer() -> None:
    host = FakeHost(THINKING_STREAM)
    events = [e async for e in host.adapter().stream(request(tools=[]))]
    streamed = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert "think" not in streamed
    assert events[-1].response.text == "Two meetings tomorrow."


async def test_invalid_tool_arguments_raise() -> None:
    with pytest.raises(LLMError, match="invalid JSON"):
        await complete(FakeHost(BAD_ARGS_STREAM).adapter(), request())


async def test_host_errors_are_mapped() -> None:
    with pytest.raises(LLMError) as info:
        await complete(FakeHost(503).adapter(), request())
    assert info.value.retryable


def test_think_filter_handles_tags_split_anywhere() -> None:
    text = "a<think>x</think>b<think>yy</think>c"
    for size in range(1, len(text) + 1):
        f = _ThinkFilter()
        out = "".join(f.feed(text[i : i + size]) for i in range(0, len(text), size)) + f.flush()
        assert out == "abc", size


async def test_extra_body_fields_are_sent() -> None:
    host = FakeHost(THINKING_STREAM)
    await complete(host.adapter(), request(tools=[], extra_body={"reasoning_effort": "none"}))
    assert host.requests[0]["reasoning_effort"] == "none"


def test_an_empty_assistant_turn_is_sent_with_empty_content() -> None:
    from meridian.llm.adapters.openai_compat import to_api_messages

    out = to_api_messages("s", [Message.user("hi"), Message(role="assistant", text="")])
    assert out[-1] == {"role": "assistant", "content": ""}
