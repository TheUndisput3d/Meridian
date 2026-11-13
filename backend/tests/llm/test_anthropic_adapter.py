"""Contract tests for the Anthropic adapter against SSE fixtures, via a mock HTTP transport."""

from __future__ import annotations

import json
from pathlib import Path

import anthropic
import httpx2
import pytest

from meridian.llm.adapters.anthropic import AnthropicAdapter, echo_content
from meridian.llm.adapters.base import complete
from meridian.llm.types import ChatRequest, LLMError, Message, TextDelta, ToolResult, ToolSpec

FIXTURES = Path(__file__).parents[1] / "fixtures" / "anthropic"

LIST_EVENTS = ToolSpec(
    name="calendar__list_events",
    description="List events on a day.",
    input_schema={
        "type": "object",
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
        "additionalProperties": False,
    },
)
OPEN_SCHEMA_TOOL = ToolSpec(
    "byo__lookup", "Lookup.", {"type": "object", "properties": {"q": {"type": "string"}}}
)


class FakeAnthropic:
    """Serves queued SSE fixtures (or error responses) and records request bodies."""

    def __init__(self, *responses: str | tuple[int, dict]) -> None:
        self.queue = list(responses)
        self.bodies: list[dict] = []
        self.headers: list[httpx2.Headers] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        self.headers.append(request.headers)
        item = self.queue.pop(0)
        if isinstance(item, tuple):
            status, body = item
            return httpx2.Response(status, json=body)
        return httpx2.Response(
            200, content=(FIXTURES / item).read_bytes(), headers={"content-type": "text/event-stream"}
        )

    def adapter(self) -> AnthropicAdapter:
        client = anthropic.AsyncAnthropic(
            api_key="test-key",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
        )
        return AnthropicAdapter(client=client, fallback_models=frozenset({"claude-sonnet-5-5"}))


def request(**overrides) -> ChatRequest:
    base = {
        "model": "claude-sonnet-5-5",
        "system": "You are Meridian's calendar agent.",
        "messages": [Message.user("What's on tomorrow?")],
        "tools": [LIST_EVENTS],
        "effort": "low",
    }
    return ChatRequest(**(base | overrides))


async def test_streams_text_and_parses_tool_call_and_usage() -> None:
    fake = FakeAnthropic("tool_call.sse")
    events = [e async for e in fake.adapter().stream(request())]
    deltas = "".join(e.text for e in events if isinstance(e, TextDelta))
    response = events[-1].response
    assert deltas == "Let me check your calendar."
    assert response.stop_reason == "tool_calls"
    assert response.tool_calls[0].name == "calendar__list_events"
    assert response.tool_calls[0].arguments == {"day": "2026-12-11"}
    assert response.usage.input_tokens == 120
    assert response.usage.cache_read_tokens == 800
    assert response.usage.output_tokens == 42
    assert response.served_by is None


async def test_request_shape_follows_current_api_rules() -> None:
    fake = FakeAnthropic("tool_call.sse")
    await complete(fake.adapter(), request(tools=[LIST_EVENTS, OPEN_SCHEMA_TOOL]))
    body = fake.bodies[0]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["output_config"] == {"effort": "low"}
    assert "temperature" not in body
    assert "thinking" not in body  # adaptive by default on current models
    strict = {t["name"]: t.get("strict") for t in body["tools"]}
    assert strict == {"calendar__list_events": True, "byo__lookup": None}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in fake.headers[0]["anthropic-beta"]


async def test_no_fallbacks_for_models_without_them() -> None:
    fake = FakeAnthropic("structured.sse")
    await complete(fake.adapter(), request(model="claude-haiku-5-5", tools=[]))
    assert "fallbacks" not in fake.bodies[0]
    assert "anthropic-beta" not in fake.headers[0]


async def test_structured_output_and_web_search() -> None:
    fake = FakeAnthropic("structured.sse")
    schema = {"type": "object", "properties": {"intent": {"type": "string"}}, "required": ["intent"]}
    response = await complete(
        fake.adapter(), request(tools=[], output_schema=("Intent", schema), web_search=True)
    )
    body = fake.bodies[0]
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    assert {"type": "web_search_20260318", "name": "web_search"} in body["tools"]
    assert response.json() == {"intent": "schedule"}


async def test_tool_loop_replays_native_assistant_content_unchanged() -> None:
    fake = FakeAnthropic("tool_call.sse", "final_answer.sse")
    adapter = fake.adapter()
    first = await complete(adapter, request())
    history = [
        Message.user("What's on tomorrow?"),
        first.message,
        Message(role="user", tool_results=[ToolResult(first.tool_calls[0].id, '{"events": 2}')]),
    ]
    second = await complete(adapter, request(messages=history))
    assistant, results = fake.bodies[1]["messages"][1:3]
    assert assistant["content"][0] == {"type": "thinking", "thinking": "", "signature": "EqQBsig"}
    assert assistant["content"][2]["type"] == "tool_use"
    assert results["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_01",
        "content": '{"events": 2}',
        "is_error": False,
    }
    assert second.text == "You have two meetings tomorrow."
    assert second.stop_reason == "end"


async def test_refusal_and_served_by_are_reported() -> None:
    fake = FakeAnthropic("refusal_served_by_fallback.sse")
    response = await complete(fake.adapter(), request(tools=[]))
    assert response.stop_reason == "refusal"
    assert response.served_by == "claude-sonnet-5"


async def test_pause_turn_is_resumed_with_the_partial_turn() -> None:
    fake = FakeAnthropic("pause_turn.sse", "final_answer.sse")
    response = await complete(fake.adapter(), request(tools=[], web_search=True))
    assert len(fake.bodies) == 2
    assert fake.bodies[1]["messages"][-1]["role"] == "assistant"
    assert response.text == "You have two meetings tomorrow."
    assert response.usage.output_tokens == 14


@pytest.mark.parametrize(("status", "retryable"), [(529, True), (500, True), (429, True), (400, False)])
async def test_api_errors_become_llm_errors(status: int, retryable: bool) -> None:
    fake = FakeAnthropic((status, {"type": "error", "error": {"type": "x", "message": "boom"}}))
    with pytest.raises(LLMError) as info:
        await complete(fake.adapter(), request())
    assert info.value.retryable is retryable
    assert info.value.provider == "anthropic"


def test_echo_content_drops_internal_blocks_before_a_fallback_boundary() -> None:
    blocks = [
        {"type": "thinking", "thinking": "", "signature": "a"},
        {"type": "text", "text": "partial"},
        {"type": "tool_use", "id": "t", "name": "x", "input": {}},
        {"type": "fallback", "from": {"model": "m1"}, "to": {"model": "m2"}},
        {"type": "thinking", "thinking": "", "signature": "b"},
        {"type": "text", "text": "rest"},
    ]
    assert [b["type"] for b in echo_content(blocks)] == ["text", "fallback", "thinking", "text"]
    plain = [{"type": "thinking", "thinking": "", "signature": "a"}, {"type": "text", "text": "x"}]
    assert echo_content(plain) == plain
