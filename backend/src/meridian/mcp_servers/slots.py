"""Deterministic meeting-slot finding. No model involved: timezones and overlaps are done in code.

Times are generated as wall-clock times in the owner's timezone (so DST days still start at 09:00),
compared as aware datetimes, and spread across days so the owner gets real alternatives.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True)
class SlotRules:
    duration: timedelta
    day_start: time = time(9, 0)
    day_end: time = time(17, 30)
    weekdays_only: bool = True
    buffer: timedelta = timedelta(minutes=10)
    step: timedelta = timedelta(minutes=30)


def _days(start: datetime, end: datetime, tz: ZoneInfo) -> list[date]:
    first, last = start.astimezone(tz).date(), end.astimezone(tz).date()
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _ceil(moment: datetime, step: timedelta, anchor: datetime) -> datetime:
    """The first time at or after ``moment`` that is a whole number of steps after ``anchor``."""
    if moment <= anchor:
        return anchor
    steps = -(-(moment - anchor) // step)  # ceiling division of timedeltas
    return anchor + steps * step


def free_slots(
    busy: list[Interval],
    *,
    window: Interval,
    rules: SlotRules,
    tz: ZoneInfo,
    now: datetime,
) -> list[Interval]:
    """Every free slot of ``rules.duration`` in the window, in time order (before spreading)."""
    found: list[Interval] = []
    earliest = max(window.start, now)
    for day in _days(window.start, window.end, tz):
        if rules.weekdays_only and day.weekday() >= 5:
            continue
        day_open = datetime.combine(day, rules.day_start, tz)
        day_close = datetime.combine(day, rules.day_end, tz)
        candidate = _ceil(max(day_open, earliest), rules.step, day_open)
        while candidate + rules.duration <= min(day_close, window.end):
            slot = Interval(candidate, candidate + rules.duration)
            # The gap before a slot is a preference for the times the finder picks. The time it
            # was asked to search from is the caller's: free is enough. Asked for a meeting from
            # 09:50, with a standup until 09:45, it skipped 09:50 and offered 10:20.
            before = timedelta(0) if candidate == day_open else rules.buffer
            padded = Interval(slot.start - before, slot.end + rules.buffer)
            if not any(padded.overlaps(b) for b in busy):
                found.append(slot)
            candidate += rules.step
    return found


def pick_nearest(
    slots: list[Interval], day_start: time, day_end: time, count: int, tz: ZoneInfo
) -> list[Interval]:
    """For each day, the slot that reaches least outside the hours ``day_start`` to ``day_end``, up
    to ``count`` days. For when nothing is free inside those hours: what is free closest to them."""

    def outside(slot: Interval) -> timedelta:
        start, end = slot.start.astimezone(tz), slot.end.astimezone(tz)
        early = datetime.combine(start.date(), day_start, tz) - start
        late = end - datetime.combine(start.date(), day_end, tz)
        return max(early, late, timedelta(0))

    best: dict[date, Interval] = {}
    for slot in slots:
        day = slot.start.astimezone(tz).date()
        if day not in best or outside(slot) < outside(best[day]):
            best[day] = slot
    return [best[day] for day in sorted(best)][:count]


def pick_spread(slots: list[Interval], count: int, tz: ZoneInfo) -> list[Interval]:
    """Up to ``count`` slots: the earliest of each day first, then more from the earliest days."""
    chosen: list[Interval] = []
    seen_days: set[date] = set()
    for slot in slots:
        day = slot.start.astimezone(tz).date()
        if day not in seen_days:
            seen_days.add(day)
            chosen.append(slot)
        if len(chosen) == count:
            break
    for slot in slots:
        if len(chosen) >= count:
            break
        if slot not in chosen:
            chosen.append(slot)
    return sorted(chosen, key=lambda s: s.start)
