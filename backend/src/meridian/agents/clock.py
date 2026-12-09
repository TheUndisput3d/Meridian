"""The current date spelled out for the models, in the owner's timezone.

Small models can't reliably turn an ISO timestamp into "tomorrow" or "next Monday" (the first eval
run had a 4B planner treating today as tomorrow), so the prompt names the dates instead.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def _day(d: datetime) -> str:
    return f"{d:%A} {d:%Y-%m-%d}"


def date_guide(now: datetime, timezone: str) -> str:
    local = now.astimezone(ZoneInfo(timezone))
    days = [local + timedelta(days=i) for i in range(1, 8)]
    monday = local + timedelta(days=7 - local.weekday())
    lines = [
        f"Now: {_day(local)}, {local:%H:%M} ({timezone}). Use local times in this timezone.",
        f"Today: {_day(local)}. Tomorrow: {_day(days[0])}.",
        'Coming days ("on Friday", "next Monday" mean the first such day after today): '
        + ", ".join(_day(d) for d in days)
        + ".",
        f"Next week: Monday {monday:%Y-%m-%d} to Sunday {monday + timedelta(days=6):%Y-%m-%d}.",
    ]
    return "\n".join(lines)
