"""Spend caps enforced in the database before every paid model call.

Reservation protocol:
1. ``reserve``: under a transaction-scoped advisory lock, sum what has been spent and what is
   currently reserved for the run, the day and the month; refuse if the worst-case cost of
   this call would cross any cap; otherwise insert a ``reserved`` row.
2. ``settle``: replace the reservation with the actual cost.

The lock serialises concurrent reservations, so two parallel agents cannot both slip under a
cap. Reservations whose call crashed before settling stop counting after ``RESERVATION_TTL``.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, func, or_, select, text, update

from meridian.core.db import Database
from meridian.llm.catalog import ModelSpec
from meridian.llm.gateway import CallRecord
from meridian.llm.models import UsageEntry
from meridian.llm.types import ChatRequest, Role, Usage

LOCK_KEY = 0x4D455249  # "MERI": one global budget lock (single owner)
RESERVATION_TTL = timedelta(minutes=15)
CHARS_PER_TOKEN = 3  # deliberately pessimistic, so estimates err on the high side


class BudgetExceededError(Exception):
    def __init__(self, scope: str, cap: Decimal, spent: Decimal, estimate: Decimal) -> None:
        super().__init__(
            f"{scope.capitalize()} spending cap of ${cap:.2f} reached "
            f"(spent or reserved ${spent:.4f}, this call could cost up to ${estimate:.4f})"
        )
        self.scope = scope
        self.cap = cap
        self.spent = spent
        self.estimate = estimate


@dataclass(frozen=True)
class Caps:
    per_run: Decimal
    daily: Decimal
    monthly: Decimal


def estimate_input_tokens(request: ChatRequest) -> int:
    size = len(request.system)
    for message in request.messages:
        size += len(message.text)
        size += sum(len(json.dumps(c.arguments)) + len(c.name) for c in message.tool_calls)
        size += sum(len(r.content) for r in message.tool_results)
        size += sum(len(json.dumps(v)) for v in message.native.values())
    size += sum(len(t.description) + len(json.dumps(t.input_schema)) for t in request.tools)
    return size // CHARS_PER_TOKEN + 1


def worst_case_cost(model: ModelSpec, request: ChatRequest) -> Decimal:
    usage = Usage(input_tokens=estimate_input_tokens(request), output_tokens=request.max_tokens)
    return model.price.cost(usage)


class LedgerMeter:
    def __init__(
        self,
        database: Database,
        caps: Caps,
        *,
        run_id: uuid.UUID | None = None,
        clock: Any = None,
    ) -> None:
        self._db = database
        self._caps = caps
        self._run_id = run_id
        self._clock = clock or (lambda: datetime.now(UTC))

    async def reserve(self, role: Role, model: ModelSpec, request: ChatRequest) -> uuid.UUID:
        paid = model.provider.paid
        estimate = worst_case_cost(model, request) if paid else Decimal(0)
        now = self._clock()
        async with self._db.session() as session:
            if paid:
                await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
                day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
                month_start = day_start.replace(day=1)
                committed = case(
                    (UsageEntry.status == "settled", UsageEntry.cost_usd),
                    else_=UsageEntry.reserved_usd,
                )
                live = or_(
                    UsageEntry.status == "settled",
                    and_(UsageEntry.status == "reserved", UsageEntry.created_at > now - RESERVATION_TTL),
                )

                async def total(*conditions: Any) -> Decimal:
                    value = await session.scalar(
                        select(func.coalesce(func.sum(committed), 0)).where(
                            UsageEntry.paid, live, *conditions
                        )
                    )
                    return Decimal(value or 0)

                checks = [
                    ("monthly", self._caps.monthly, await total(UsageEntry.created_at >= month_start)),
                    ("daily", self._caps.daily, await total(UsageEntry.created_at >= day_start)),
                ]
                if self._run_id is not None:
                    checks.append(
                        ("per-run", self._caps.per_run, await total(UsageEntry.run_id == self._run_id))
                    )
                for scope, cap, spent in checks:
                    if spent + estimate > cap:
                        raise BudgetExceededError(scope, cap, spent, estimate)
            entry = UsageEntry(
                run_id=self._run_id,
                role=role,
                model=model.id,
                provider=model.provider.name,
                paid=paid,
                status="reserved",
                reserved_usd=estimate,
                created_at=now,
            )
            session.add(entry)
            await session.flush()
            return entry.id

    async def settle(self, ticket: uuid.UUID, record: CallRecord) -> None:
        async with self._db.session() as session:
            await session.execute(
                update(UsageEntry)
                .where(UsageEntry.id == ticket)
                .values(
                    status="settled",
                    model=record.model,
                    cost_usd=record.cost_usd,
                    input_tokens=record.usage.input_tokens,
                    output_tokens=record.usage.output_tokens,
                    cache_read_tokens=record.usage.cache_read_tokens,
                    cache_write_tokens=record.usage.cache_write_tokens,
                    latency_ms=record.latency_ms,
                    error=record.error,
                )
            )
