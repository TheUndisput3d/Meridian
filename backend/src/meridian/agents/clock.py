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
    """Today, and a table from the words the owner uses for a day to its date.

    A model asked for "Thursday next week" should find the date, not work it out: asked to add
    days to a date, a small model was a day off and then named the wrong weekday to the owner.

    Each way of saying a day is its own row with one date. Two earlier layouts were lists of days
    ("the rest of this week", then "next week"; later "the next seven days", then "next week").
    Both showed several Sundays, and a meeting asked for "on Sunday" was booked a week late: the
    model took the Sunday from the wrong list. The convention: a weekday on its own is the next
    one to come, and "next Tuesday" is the Tuesday of next week.
    """
    local = now.astimezone(ZoneInfo(timezone))
    this_monday = local - timedelta(days=local.weekday())
    next_monday = this_monday + timedelta(days=7)
    rows = []
    for d in (local + timedelta(days=i) for i in range(1, 8)):
        names = f'"{d:%A}", "this {d:%A}"' if d < next_monday else f'"{d:%A}"'
        rows.append(f"- {names}: {d:%Y-%m-%d}")
    for d in (next_monday + timedelta(days=i) for i in range(7)):
        rows.append(f'- "next {d:%A}", "{d:%A} next week": {d:%Y-%m-%d}')
    for name, start in (
        ("this week", this_monday),
        ("next week", next_monday),
        ("the week after next", next_monday + timedelta(days=7)),
    ):
        rows.append(f'- "{name}": {_day(start)} to {_day(start + timedelta(days=6))}')
    return "\n".join(
        [
            f"Now: {_day(local)}, {local:%H:%M} ({timezone}). All times are on the owner's clock.",
            # "After 20 mins" was read as "any time later than that": the model searched for a free
            # slot from then on and booked the first one offered.
            'An amount of time from now ("in" or "after" so many minutes or hours) names one exact '
            "time: now plus that amount, not some later time.",
            f"Today: {_day(local)}. Tomorrow: {_day(local + timedelta(days=1))}.",
            "What the owner's words for a day mean. Find the words in this table and take the date "
            "from it; don't work a date out yourself.",
            *rows,
        ]
    )
