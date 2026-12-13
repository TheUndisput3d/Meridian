from datetime import UTC, datetime

from meridian.agents.clock import date_guide


def test_the_guide_names_today_and_gives_each_way_of_saying_a_day_one_date() -> None:
    # 23:30 UTC on Tuesday is already Wednesday in Auckland.
    guide = date_guide(datetime(2026, 12, 8, 23, 30, tzinfo=UTC), "Pacific/Auckland")
    assert "Today: Wednesday 2026-12-09." in guide
    assert "Tomorrow: Thursday 2026-12-10." in guide
    rows = guide.splitlines()
    # A weekday on its own is the next one to come; the days left in this week are also "this ...".
    assert '- "Thursday", "this Thursday": 2026-12-10' in rows
    assert '- "Sunday", "this Sunday": 2026-12-13' in rows
    assert '- "Monday": 2026-12-14' in rows
    assert '- "Wednesday": 2026-12-16' in rows
    # "Next Tuesday" is the Tuesday of next week.
    assert '- "next Monday", "Monday next week": 2026-12-14' in rows
    assert '- "next Thursday", "Thursday next week": 2026-12-17' in rows
    assert '- "next Sunday", "Sunday next week": 2026-12-20' in rows
    assert '- "this week": Monday 2026-12-07 to Sunday 2026-12-13' in rows
    assert '- "next week": Monday 2026-12-14 to Sunday 2026-12-20' in rows
    assert '- "the week after next": Monday 2026-12-21 to Sunday 2026-12-27' in rows
    # One row per way of saying it: "Sunday" cannot be read off two lists.
    assert len([row for row in rows if row.startswith('- "Sunday"')]) == 1
    assert len([row for row in rows if row.startswith('- "next Sunday"')]) == 1


def test_the_guide_states_the_time_now_on_the_owners_clock() -> None:
    # 16:40 UTC is 22:25 in Kathmandu.
    guide = date_guide(datetime(2026, 12, 12, 16, 40, tzinfo=UTC), "Asia/Kathmandu")
    lines = guide.splitlines()
    assert lines[0].startswith("Now: Saturday 2026-12-12, 22:25 (Asia/Kathmandu).")
    # How "in 20 minutes" and "after 20 mins" are read is said once, next to the time.
    assert lines[1].startswith("An amount of time from now")
    assert "names one exact time: now plus that amount" in lines[1]


def test_on_a_monday_next_week_starts_in_seven_days() -> None:
    guide = date_guide(datetime(2026, 12, 14, 9, 0, tzinfo=UTC), "Europe/London")
    assert "Today: Monday 2026-12-14." in guide
    assert '- "Tuesday", "this Tuesday": 2026-12-15' in guide
    assert '- "Monday": 2026-12-21' in guide
    assert '- "next Monday", "Monday next week": 2026-12-21' in guide


def test_on_a_sunday_every_coming_day_is_in_next_week() -> None:
    guide = date_guide(datetime(2026, 12, 13, 9, 0, tzinfo=UTC), "Europe/London")
    assert "Tomorrow: Monday 2026-12-14." in guide
    assert '- "Monday": 2026-12-14' in guide
    assert '- "Sunday": 2026-12-20' in guide
    assert '"this Monday"' not in guide
    assert '- "next Sunday", "Sunday next week": 2026-12-20' in guide
