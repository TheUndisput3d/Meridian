from decimal import Decimal

import pytest

from meridian.llm.adapters.fake import ScriptedLLM, Step
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.gateway import CallRecord, Gateway, PaidProviderNotAllowedError
from meridian.llm.types import ChatRequest, LLMError, Message, TextDelta, Usage

KEYS = {"ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k"}


def make_gateway(
    mode_id: str, fake: ScriptedLLM, provider: str, **kwargs
) -> tuple[Gateway, list[CallRecord]]:
    catalog = load_catalog(default_config_dir(), KEYS)
    records: list[CallRecord] = []

    async def sink(record: CallRecord) -> None:
        records.append(record)

    gateway = Gateway(
        catalog,
        catalog.mode(mode_id),
        env=KEYS,
        allow_paid=kwargs.pop("allow_paid", True),
        adapters={provider: fake},
        usage_sink=sink,
        **kwargs,
    )
    return gateway, records


def req() -> ChatRequest:
    return ChatRequest(model="", system="s", messages=[Message.user("hi")])


async def test_role_resolves_to_mode_model_and_effort() -> None:
    fake = ScriptedLLM([Step(text="a"), Step(text="b")])
    gateway, _ = make_gateway("claude-balanced", fake, "anthropic")
    await gateway.complete("orchestrator", req())
    await gateway.complete("specialist", req())
    assert [(r.model, r.effort) for r in fake.requests] == [
        ("claude-sonnet-5-5", "medium"),
        ("claude-haiku-5-5", "low"),
    ]


async def test_usage_and_cost_are_reported_per_call() -> None:
    fake = ScriptedLLM([Step(text="hi", usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000))])
    gateway, records = make_gateway("claude-max", fake, "anthropic")
    await gateway.complete("orchestrator", req())
    (record,) = records
    assert record.model == "claude-opus-5-5"
    assert record.role == "orchestrator"
    assert record.cost_usd == Decimal("24")
    assert record.ok


async def test_stream_yields_text_deltas_then_completion() -> None:
    fake = ScriptedLLM([Step(text="hello there, this is long")], chunk=5)
    gateway, _ = make_gateway("open-local", fake, "ollama")
    events = [e async for e in gateway.stream("orchestrator", req())]
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "hello there, this is long"


async def test_failed_calls_are_recorded_and_reraised() -> None:
    gateway, records = make_gateway("open-local", ScriptedLLM([]), "ollama")
    with pytest.raises(LLMError):
        await gateway.complete("orchestrator", req())
    assert records[0].ok is False


async def test_budget_guard_runs_before_paid_calls_only() -> None:
    seen: list[str] = []

    async def guard(model, request) -> None:
        seen.append(model.id)

    paid, _ = make_gateway("claude-economy", ScriptedLLM([Step(text="x")]), "anthropic", budget_guard=guard)
    await paid.complete("orchestrator", req())
    local, _ = make_gateway("open-local", ScriptedLLM([Step(text="x")]), "ollama", budget_guard=guard)
    await local.complete("orchestrator", req())
    assert seen == ["claude-haiku-5-5"]


async def test_budget_guard_can_refuse_a_call() -> None:
    class OverBudgetError(Exception):
        pass

    async def guard(model, request) -> None:
        raise OverBudgetError

    fake = ScriptedLLM([Step(text="x")])
    gateway, _ = make_gateway("claude-economy", fake, "anthropic", budget_guard=guard)
    with pytest.raises(OverBudgetError):
        await gateway.complete("orchestrator", req())
    assert fake.requests == []


async def test_paid_adapters_cannot_be_constructed_when_not_allowed() -> None:
    catalog = load_catalog(default_config_dir(), KEYS)
    gateway = Gateway(catalog, catalog.mode("claude-balanced"), env=KEYS, allow_paid=False)
    with pytest.raises(PaidProviderNotAllowedError):
        await gateway.complete("orchestrator", req())
