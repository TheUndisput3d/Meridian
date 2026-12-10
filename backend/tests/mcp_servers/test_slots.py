from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from meridian.mcp_servers.slots import Interval, SlotRules, free_slots, pick_spread

TZ = ZoneInfo("Europe/London")


def at(day: int, hour: int, minute: int = 0, month: int = 1, year: int = 2027) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=TZ)


RULES = SlotRules(duration=timedelta(minutes=30))
NOW = at(11, 8)  # Monday 11 January 2027, 08:00


def test_respects_working_hours_weekends_and_buffers() -> None:
    busy = [Interval(at(11, 9), at(11, 10))]
    slots = free_slots(busy, window=Interval(at(11, 0), at(18, 0)), rules=RULES, tz=TZ, now=NOW)
    first = slots[0]
    assert first.start == at(11, 10, 30)  # 10:00 is inside the 10-minute buffer after the meeting
    assert all(s.start.time() >= time(9) and s.end.time() <= time(17, 30) for s in slots)
    assert not any(s.start.weekday() >= 5 for s in slots)
    assert slots[-1].end == at(15, 17, 30)  # Friday's last slot; the weekend is skipped


def test_the_time_asked_from_is_offered_when_it_is_free() -> None:
    """A standup until 09:45 and a search from 09:50: the gap of five minutes is the caller's
    business, and 09:50 is the first time offered. Later times still keep their gap."""
    busy = [Interval(at(11, 9, 30), at(11, 9, 45)), Interval(at(11, 11), at(11, 12))]
    from_ten_to = SlotRules(duration=timedelta(minutes=30), day_start=time(9, 50))
    slots = free_slots(busy, window=Interval(at(11, 0), at(11, 23)), rules=from_ten_to, tz=TZ, now=NOW)
    assert [s.start for s in slots[:3]] == [at(11, 9, 50), at(11, 10, 20), at(11, 12, 20)]
    # A time that is taken is not offered because it was asked for.
    taken = SlotRules(duration=timedelta(minutes=30), day_start=time(9, 30))
    slots = free_slots(busy, window=Interval(at(11, 0), at(11, 23)), rules=taken, tz=TZ, now=NOW)
    assert slots[0].start == at(11, 10)


def test_never_offers_the_past_and_aligns_to_the_step() -> None:
    slots = free_slots([], window=Interval(at(11, 0), at(11, 23)), rules=RULES, tz=TZ, now=at(11, 13, 7))
    assert slots[0].start == at(11, 13, 30)


def test_a_full_day_offers_nothing() -> None:
    busy = [Interval(at(12, 8), at(12, 18))]
    slots = free_slots(busy, window=Interval(at(12, 0), at(12, 23)), rules=RULES, tz=TZ, now=NOW)
    assert slots == []


def test_spreads_across_days() -> None:
    slots = free_slots([], window=Interval(at(11, 0), at(15, 23)), rules=RULES, tz=TZ, now=NOW)
    picked = pick_spread(slots, 3, TZ)
    assert [s.start for s in picked] == [at(11, 9), at(12, 9), at(13, 9)]
    assert len(pick_spread(slots[:2], 3, TZ)) == 2


def test_afternoons_only_and_weekends_when_asked() -> None:
    rules = SlotRules(duration=timedelta(hours=1), day_start=time(13), day_end=time(17), weekdays_only=False)
    slots = free_slots([], window=Interval(at(16, 0), at(17, 23)), rules=rules, tz=TZ, now=NOW)
    assert {s.start.date().day for s in slots} == {16, 17}
    assert slots[0].start == at(16, 13)
    assert slots[-1].end == at(17, 17)


@pytest.mark.parametrize("day", [28, 29])  # the clocks go forward on 28 March 2027 in London
def test_wall_clock_hours_survive_dst(day: int) -> None:
    slots = free_slots(
        [],
        window=Interval(at(day, 0, month=3), at(day, 23, month=3)),
        rules=SlotRules(duration=timedelta(minutes=30), weekdays_only=False),
        tz=TZ,
        now=at(1, 0, month=3),
    )
    assert slots[0].start.hour == 9
    assert slots[0].start.utcoffset() == (timedelta(hours=1) if day >= 28 else timedelta(0))
