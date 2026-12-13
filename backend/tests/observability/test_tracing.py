"""Spans for a turn: the turn, each agent, each model call (tokens, cost) and each MCP tool call."""

from __future__ import annotations

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from evals.test_harness import run, scenario, scripted
from meridian.observability import tracing

EXPORTER = InMemorySpanExporter()


@pytest.fixture(scope="module", autouse=True)
def provider() -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
    trace.set_tracer_provider(provider)  # the API allows this once per process; this module owns it


@pytest.fixture(autouse=True)
def fresh() -> None:
    EXPORTER.clear()
    tracing._content = False


def spans() -> dict[str, list]:
    out: dict[str, list] = {}
    for span in EXPORTER.get_finished_spans():
        out.setdefault(span.name, []).append(span)
    return out


async def test_a_turn_is_traced_without_content() -> None:
    s = scenario(category="tasks", request="Remind me to renew the car insurance.", expect={})
    await run(s, scripted("tasks", ("tasks__create_task", {"title": "Renew the car insurance"})))
    by_name = spans()

    turn = by_name["turn"][0]
    assert turn.attributes["openinference.span.kind"] == "CHAIN"
    assert turn.attributes["meridian.mode"] == "claude-balanced"
    agent = by_name["agent tasks"][0]
    assert agent.parent.span_id == turn.context.span_id
    tool = by_name["tool tasks.create_task"][0]
    assert tool.attributes["openinference.span.kind"] == "TOOL"
    # A turn is flat: each model call of an agent and each tool call is a step directly under it.
    assert tool.parent.span_id == turn.context.span_id
    llm = [x for name, group in by_name.items() if name.startswith("llm ") for x in group]
    assert {x.attributes["meridian.role"] for x in llm} >= {"orchestrator", "specialist"}
    assert all(x.attributes["llm.token_count.total"] == 120 for x in llm)
    assert all(x.attributes["llm.cost.total"] > 0 for x in llm)
    # Privacy by default: no goals, arguments or answers in any span.
    for span in EXPORTER.get_finished_spans():
        assert not {"input.value", "output.value"} & set(span.attributes or {}), span.name


async def test_content_previews_are_opt_in() -> None:
    tracing._content = True
    s = scenario(category="tasks", request="Remind me to renew the car insurance.", expect={})
    await run(s, scripted("tasks", ("tasks__create_task", {"title": "Renew the car insurance"})))
    tool = spans()["tool tasks.create_task"][0]
    assert "car insurance" in tool.attributes["input.value"]


def test_without_an_endpoint_tracing_stays_off() -> None:
    assert tracing.setup_tracing("x", "") is False
