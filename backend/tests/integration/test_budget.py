import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from meridian.llm.budget import BudgetExceededError, Caps, LedgerMeter, worst_case_cost
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.gateway import CallRecord
from meridian.llm.models import UsageEntry
from meridian.llm.types import ChatRequest, Message, Usage

pytestmark = pytest.mark.integration

CATALOG = load_catalog(default_config_dir(), {"ANTHROPIC_API_KEY": "k"})
SONNET = CATALOG.models["claude-sonnet-5-5"]
QWEN = CATALOG.models["qwen3:4b-instruct-2507"]
# Worst case for this request on Sonnet: tiny input + 1000 output tokens at $10/MTok ~= $0.01
REQUEST = ChatRequest(model="", system="s", messages=[Message.user("hello")], max_tokens=1000)
BIG = Caps(per_run=Decimal(100), daily=Decimal(100), monthly=Decimal(100))


@pytest.fixture
async def ledger(clean_database):
    async with clean_database.session() as session:
        await session.execute(text("TRUNCATE usage_ledger"))
    return clean_database


def record(cost: str, model: str = "claude-sonnet-5-5") -> CallRecord:
    return CallRecord("orchestrator", model, "anthropic", Usage(10, 20), Decimal(cost), 5, True)


async def test_reserve_then_settle_records_actual_usage(ledger) -> None:
    meter = LedgerMeter(ledger, BIG)
    ticket = await meter.reserve("orchestrator", SONNET, REQUEST)
    await meter.settle(ticket, record("0.0042"))
    async with ledger.session() as session:
        entry = await session.get(UsageEntry, ticket)
    assert entry.status == "settled"
    assert entry.cost_usd == Decimal("0.0042")
    assert entry.reserved_usd == worst_case_cost(SONNET, REQUEST)
    assert entry.output_tokens == 20


async def test_daily_cap_refuses_calls_that_could_cross_it(ledger) -> None:
    meter = LedgerMeter(ledger, Caps(per_run=Decimal(1), daily=Decimal("0.025"), monthly=Decimal(1)))
    first = await meter.reserve("orchestrator", SONNET, REQUEST)
    await meter.settle(first, record("0.015"))
    with pytest.raises(BudgetExceededError) as info:
        await meter.reserve("orchestrator", SONNET, REQUEST)
    assert info.value.scope == "daily"


async def test_open_reservations_count_against_caps(ledger) -> None:
    meter = LedgerMeter(ledger, Caps(per_run=Decimal(1), daily=Decimal("0.015"), monthly=Decimal(1)))
    await meter.reserve("orchestrator", SONNET, REQUEST)  # never settled (in flight)
    with pytest.raises(BudgetExceededError):
        await meter.reserve("orchestrator", SONNET, REQUEST)


async def test_stale_reservations_stop_counting(ledger) -> None:
    caps = Caps(per_run=Decimal(1), daily=Decimal("0.015"), monthly=Decimal(1))
    now = datetime.now(UTC)
    earlier = LedgerMeter(ledger, caps, clock=lambda: now - timedelta(minutes=30))
    await earlier.reserve("orchestrator", SONNET, REQUEST)  # crashed before settling
    await LedgerMeter(ledger, caps, clock=lambda: now).reserve("orchestrator", SONNET, REQUEST)


async def test_per_run_cap_is_scoped_to_the_run(ledger) -> None:
    caps = Caps(per_run=Decimal("0.015"), daily=Decimal(1), monthly=Decimal(1))
    run_a = LedgerMeter(ledger, caps, run_id=uuid.uuid4())
    await run_a.settle(await run_a.reserve("orchestrator", SONNET, REQUEST), record("0.012"))
    with pytest.raises(BudgetExceededError) as info:
        await run_a.reserve("specialist", SONNET, REQUEST)
    assert info.value.scope == "per-run"
    run_b = LedgerMeter(ledger, caps, run_id=uuid.uuid4())
    await run_b.reserve("orchestrator", SONNET, REQUEST)


async def test_local_models_are_recorded_but_never_capped(ledger) -> None:
    meter = LedgerMeter(ledger, Caps(per_run=Decimal(0), daily=Decimal(0), monthly=Decimal(0)))
    ticket = await meter.reserve("orchestrator", QWEN, REQUEST)
    await meter.settle(ticket, record("0", model=QWEN.id))
    async with ledger.session() as session:
        entry = await session.get(UsageEntry, ticket)
    assert entry.paid is False


async def test_concurrent_reservations_cannot_both_slip_under_the_cap(ledger) -> None:
    # Room for exactly one worst-case reservation; ten agents race for it.
    estimate = worst_case_cost(SONNET, REQUEST)
    caps = Caps(per_run=Decimal(1), daily=estimate * Decimal("1.5"), monthly=Decimal(1))
    meters = [LedgerMeter(ledger, caps) for _ in range(10)]
    results = await asyncio.gather(
        *(m.reserve("specialist", SONNET, REQUEST) for m in meters), return_exceptions=True
    )
    assert sum(not isinstance(r, Exception) for r in results) == 1
    assert all(isinstance(r, BudgetExceededError) for r in results if isinstance(r, Exception))
    async with ledger.session() as session:
        rows = (await session.scalars(select(UsageEntry))).all()
    assert len(rows) == 1
