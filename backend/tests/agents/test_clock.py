from datetime import UTC, datetime

from meridian.agents.clock import date_guide


def test_the_guide_names_today_tomorrow_and_the_coming_weekdays_in_local_time() -> None:
    # 23:30 UTC on Tuesday is already Wednesday in Auckland.
    guide = date_guide(datetime(2026, 12, 8, 23, 30, tzinfo=UTC), "Pacific/Auckland")
    assert "Today: Wednesday 2026-12-09." in guide
    assert "Tomorrow: Thursday 2026-12-10." in guide
    assert "Monday 2026-12-14" in guide  # "next Monday"
    assert "Next week: Monday 2026-12-14 to Sunday 2026-12-20." in guide


def test_on_a_monday_next_week_starts_in_seven_days() -> None:
    guide = date_guide(datetime(2026, 12, 14, 9, 0, tzinfo=UTC), "Europe/London")
    assert "Today: Monday 2026-12-14." in guide
    assert "Next week: Monday 2026-12-21" in guide
