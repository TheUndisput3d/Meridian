from zoneinfo import ZoneInfo

import pytest

from meridian.workflows.followups import match_reply, new_text

TZ = ZoneInfo("Europe/London")
# Tue 12 Jan 14:00, Wed 13 Jan 10:00, Thu 14 Jan 14:00
SLOTS = [
    {"start": "2027-01-12T14:00:00Z", "end": "2027-01-12T14:30:00Z"},
    {"start": "2027-01-13T10:00:00Z", "end": "2027-01-13T10:30:00Z"},
    {"start": "2027-01-14T14:00:00Z", "end": "2027-01-14T14:30:00Z"},
]


@pytest.mark.parametrize(
    ("reply", "index"),
    [
        ("Tuesday works for me", 0),
        ("wed is best", 1),
        ("Option 3 please", 2),
        ("The second one is great", 1),
        ("Let's do the 13th", 1),
        ("Thursday at 2pm", 2),
        ("Thu 14:00 works", 2),
        ("Hi Alex, the first option works for me. See you then!", 0),
    ],
)
def test_clear_replies_pick_one_slot(reply: str, index: int) -> None:
    assert match_reply(reply, SLOTS, TZ).index == index


@pytest.mark.parametrize(
    "reply",
    [
        "2pm works",  # Tuesday and Thursday are both at 14:00
        "None of these work, sorry",
        "Thanks! Will check and get back to you.",
        "Friday?",
        "",
    ],
)
def test_vague_or_negative_replies_pick_nothing(reply: str) -> None:
    assert match_reply(reply, SLOTS, TZ).index is None


def test_quoted_history_is_ignored() -> None:
    body = (
        "Wednesday please\n\nOn Mon, 11 Jan 2027 Alex wrote:\n"
        "> Tuesday 14:00, Wednesday 10:00 or Thursday 14:00?"
    )
    assert new_text(body) == "Wednesday please"
    assert match_reply(body, SLOTS, TZ).index == 1
