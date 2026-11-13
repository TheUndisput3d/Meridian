"""Contract tests for the OpenAI Responses adapter against SSE fixtures, via a mock transport."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import openai
import pytest

from meridian.llm.adapters.base import complete
from meridian.llm.adapters.openai_responses import OpenAIResponsesAdapter
from meridian.llm.types import ChatRequest, LLMError, Message, TextDelta, ToolResult, ToolSpec

FIXTURES = Path(__file__).parents[1] / "fixtures" / "openai"
LIST_EVENTS = ToolSpec(
    "calendar__list_events",
    "List events on a day.",
    {
        "type": "object",
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
        "additionalProperties": False,
    },
)


class FakeOpenAI:
    def __init__(self, *responses: str | tuple[int, dict]) -> None:
        self.queue = list(responses)
        self.bodies: list[dict] = []
        self.paths: list[str] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        self.paths.append(request.url.path)
        item = self.queue.pop(0)
        if isinstance(item, tuple):
            return httpx2.Response(item[0], json=item[1])
        return httpx2.Response(
            200, content=(FIXTURES / item).read_bytes(), headers={"content-type": "text/event-stream"}
        )

    def adapter(self) -> OpenAIResponsesAdapter:
        client = openai.AsyncOpenAI(
            api_key="test-key",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
        )
        return OpenAIResponsesAdapter(client=client)


def request(**overrides) -> ChatRequest:
    base = {
        "model": "gpt-6.2-sol",
        "system": "You are Meridian's calendar agent.",
        "messages": [Message.user("What's on tomorrow?")],
        "tools": [LIST_EVENTS],
        "effort": "low",
    }
    return ChatRequest(**(base | overrides))


async def test_streams_text_and_parses_tool_call_and_usage() -> None:
    fake = FakeOpenAI("tool_call.sse")
    events = [e async for e in fake.adapter().stream(request())]
    response = events[-1].response
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Let me check your calendar."
    assert response.stop_reason == "tool_calls"
    assert response.tool_calls[0].id == "call_01"
    assert response.tool_calls[0].arguments == {"day": "2026-12-11"}
    assert response.usage.input_tokens == 200
    assert response.usage.cache_read_tokens == 800
    assert response.usage.output_tokens == 42


async def test_request_shape() -> None:
    fake = FakeOpenAI("tool_call.sse")
    await complete(fake.adapter(), request())
    body = fake.bodies[0]
    assert fake.paths[0] == "/v1/responses"
    assert body["instructions"] == "You are Meridian's calendar agent."
    assert body["store"] is False
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["reasoning"] == {"effort": "low"}
    assert body["parallel_tool_calls"] is True
    assert body["tools"][0] == {
        "type": "function",
        "name": "calendar__list_events",
        "description": "List events on a day.",
        "parameters": LIST_EVENTS.input_schema,
        "strict": True,
    }
    assert "temperature" not in body


async def test_tool_loop_replays_reasoning_and_sends_function_output() -> None:
    fake = FakeOpenAI("tool_call.sse", "final_answer.sse")
    adapter = fake.adapter()
    first = await complete(adapter, request())
    history = [
        Message.user("What's on tomorrow?"),
        first.message,
        Message(role="user", tool_results=[ToolResult("call_01", '{"events": 2}')]),
    ]
    second = await complete(adapter, request(messages=history))
    items = fake.bodies[1]["input"]
    assert items[0] == {"role": "user", "content": "What's on tomorrow?"}
    assert items[1]["type"] == "reasoning"
    assert items[1]["encrypted_content"] == "gAAAAenc"
    assert items[3]["type"] == "function_call"
    assert items[4] == {"type": "function_call_output", "call_id": "call_01", "output": '{"events": 2}'}
    assert second.text == "You have two meetings tomorrow."
    assert second.stop_reason == "end"


async def test_structured_output_and_web_search() -> None:
    fake = FakeOpenAI("structured.sse")
    schema = {
        "type": "object",
        "properties": {"intent": {"type": "string"}},
        "required": ["intent"],
        "additionalProperties": False,
    }
    response = await complete(
        fake.adapter(),
        request(model="gpt-6-luna", tools=[], output_schema=("Intent", schema), web_search=True),
    )
    body = fake.bodies[0]
    assert body["text"]["format"] == {
        "type": "json_schema",
        "name": "Intent",
        "schema": schema,
        "strict": True,
    }
    assert body["tools"] == [{"type": "web_search"}]
    assert response.json() == {"intent": "schedule"}


async def test_truncation_and_refusal_are_mapped() -> None:
    fake = FakeOpenAI("truncated.sse", "refusal.sse")
    adapter = fake.adapter()
    assert (await complete(adapter, request(tools=[]))).stop_reason == "max_tokens"
    assert (await complete(adapter, request(tools=[]))).stop_reason == "refusal"


@pytest.mark.parametrize(("status", "retryable"), [(500, True), (429, True), (400, False)])
async def test_api_errors_become_llm_errors(status: int, retryable: bool) -> None:
    fake = FakeOpenAI((status, {"error": {"message": "boom", "type": "x"}}))
    with pytest.raises(LLMError) as info:
        await complete(fake.adapter(), request())
    assert info.value.retryable is retryable
