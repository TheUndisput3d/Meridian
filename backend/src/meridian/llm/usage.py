"""Settings → Usage: what the models cost and how close spending is to the caps.

Totals are computed the same way the budget enforces them (llm/budget.py): settled calls count their
real cost, reservations still in flight count their worst-case estimate, days and months are UTC.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Date

from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.llm.budget import RESERVATION_TTL
from meridian.llm.catalog import get_catalog
from meridian.llm.models import UsageEntry

router = APIRouter(prefix="/api/usage", tags=["usage"])
HISTORY_DAYS = 30


class Spend(BaseModel):
    spent_usd: Decimal
    cap_usd: Decimal


class Day(BaseModel):
    day: date
    cost_usd: Decimal
    calls: int
    tokens: int


class ModelUsage(BaseModel):
    model: str
    label: str
    provider: str
    paid: bool
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cost_usd: Decimal
    avg_latency_ms: int | None


class UsageOut(BaseModel):
    today: Spend
    month: Spend
    per_run_cap_usd: Decimal
    days: list[Day]
    models: list[ModelUsage]


def _committed() -> Any:
    return case((UsageEntry.status == "settled", UsageEntry.cost_usd), else_=UsageEntry.reserved_usd)


def _live(now: datetime) -> Any:
    return or_(
        UsageEntry.status == "settled",
        and_(UsageEntry.status == "reserved", UsageEntry.created_at > now - RESERVATION_TTL),
    )


async def _spent(session: AsyncSession, since: datetime, now: datetime) -> Decimal:
    value = await session.scalar(
        select(func.coalesce(func.sum(_committed()), 0)).where(
            UsageEntry.paid, _live(now), UsageEntry.created_at >= since
        )
    )
    return Decimal(value or 0)


async def usage_summary(session: AsyncSession, settings: Any, now: datetime | None = None) -> UsageOut:
    now = now or datetime.now(UTC)
    labels = {model_id: spec.label for model_id, spec in get_catalog().models.items()}
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    since = day_start - timedelta(days=HISTORY_DAYS - 1)
    in_window = and_(UsageEntry.created_at >= since, _live(now))
    paid_cost = func.coalesce(func.sum(case((UsageEntry.paid, _committed()), else_=0)), 0)

    day_col = cast(func.timezone("UTC", UsageEntry.created_at), Date)
    by_day = {
        row.day: row
        for row in await session.execute(
            select(
                day_col.label("day"),
                paid_cost.label("cost"),
                func.count().label("calls"),
                func.sum(UsageEntry.input_tokens + UsageEntry.output_tokens).label("tokens"),
            )
            .where(in_window)
            .group_by(day_col)
        )
    }
    days = []
    for offset in range(HISTORY_DAYS):
        d = (since + timedelta(days=offset)).date()
        row = by_day.get(d)
        days.append(
            Day(
                day=d,
                cost_usd=Decimal(row.cost) if row else Decimal(0),
                calls=row.calls if row else 0,
                tokens=int(row.tokens or 0) if row else 0,
            )
        )

    models = [
        ModelUsage(
            model=row.model,
            label=labels.get(row.model, row.model),
            provider=row.provider,
            paid=row.paid,
            calls=row.calls,
            errors=row.errors,
            input_tokens=int(row.input_tokens or 0),
            output_tokens=int(row.output_tokens or 0),
            cache_read_tokens=int(row.cache_read or 0),
            cost_usd=Decimal(row.cost or 0),
            avg_latency_ms=int(row.latency) if row.latency is not None else None,
        )
        for row in await session.execute(
            select(
                UsageEntry.model,
                UsageEntry.provider,
                UsageEntry.paid,
                func.count().label("calls"),
                func.count(UsageEntry.error).label("errors"),
                func.sum(UsageEntry.input_tokens).label("input_tokens"),
                func.sum(UsageEntry.output_tokens).label("output_tokens"),
                func.sum(UsageEntry.cache_read_tokens).label("cache_read"),
                paid_cost.label("cost"),
                func.avg(UsageEntry.latency_ms).label("latency"),
            )
            .where(in_window)
            .group_by(UsageEntry.model, UsageEntry.provider, UsageEntry.paid)
            .order_by(paid_cost.desc(), func.count().desc())
        )
    ]
    return UsageOut(
        today=Spend(spent_usd=await _spent(session, day_start, now), cap_usd=settings.budget_daily_usd),
        month=Spend(spent_usd=await _spent(session, month_start, now), cap_usd=settings.budget_monthly_usd),
        per_run_cap_usd=settings.budget_per_run_usd,
        days=days,
        models=models,
    )


@router.get("", response_model=UsageOut)
async def get_usage(db: DbSession, _: CurrentUser, settings: AppSettings) -> UsageOut:
    return await usage_summary(db, settings)
