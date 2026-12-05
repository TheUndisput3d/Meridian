"""Settings → Usage: totals match how the budget counts spending."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from meridian.llm.models import UsageEntry
from meridian.llm.usage import usage_summary
from meridian.settings import Settings

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)


def entry(**kw) -> UsageEntry:
    base = dict(
        role="specialist",
        model="claude-haiku-5-5",
        provider="anthropic",
        paid=True,
        status="settled",
        reserved_usd=Decimal("0.05"),
        cost_usd=Decimal("0.01"),
        input_tokens=1000,
        output_tokens=200,
        latency_ms=900,
        created_at=NOW - timedelta(hours=1),
    )
    return UsageEntry(**(base | kw))


async def test_usage_counts_settled_costs_and_live_reservations(clean_database) -> None:
    async with clean_database.session() as session:
        session.add_all(
            [
                entry(),
                entry(status="reserved", cost_usd=None, created_at=NOW - timedelta(minutes=2)),  # in flight
                entry(
                    status="reserved", cost_usd=None, created_at=NOW - timedelta(hours=2)
                ),  # stale: ignored
                entry(created_at=NOW - timedelta(days=3), cost_usd=Decimal("0.30")),  # this month, not today
                entry(
                    model="qwen3:4b-instruct",
                    provider="ollama",
                    paid=False,
                    cost_usd=Decimal(0),
                    reserved_usd=Decimal(0),
                    latency_ms=3000,
                    error="timeout",
                ),
            ]
        )
    settings = Settings(_env_file=None, environment="test")
    async with clean_database.session() as session:
        usage = await usage_summary(session, settings, now=NOW)

    assert usage.today.spent_usd == Decimal("0.06")
    assert usage.month.spent_usd == Decimal("0.36")
    assert usage.today.cap_usd == settings.budget_daily_usd
    assert len(usage.days) == 30
    assert usage.days[-1].day == NOW.date()
    assert usage.days[-1].cost_usd == Decimal("0.06")
    assert usage.days[-1].calls == 3
    assert usage.days[-4].cost_usd == Decimal("0.30")

    by_model = {m.model: m for m in usage.models}
    assert by_model["claude-haiku-5-5"].calls == 3
    assert by_model["claude-haiku-5-5"].cost_usd == Decimal("0.36")
    local = by_model["qwen3:4b-instruct"]
    assert (local.paid, local.errors, local.cost_usd, local.avg_latency_ms) == (False, 1, Decimal(0), 3000)
    assert usage.models[0].model == "claude-haiku-5-5"  # most expensive first


async def test_the_usage_endpoint_starts_at_zero(api) -> None:
    response = await api.get("/api/usage")
    assert response.status_code == 200
    assert response.json()["today"]["spent_usd"] in ("0", "0.000000", 0)
