"""Eval scenarios: what the owner asks, the account it happens in, and what a good outcome looks like.

Scenarios live in ``scenarios/*.yaml`` (a list per file). Checks are on what the agents *produced*
(the approval cards, automatic changes, the answer), never on how they got there, so any mode or
strategy can be compared on the same suite.
"""

from __future__ import annotations

from importlib import resources
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

Category = Literal["read", "send", "reply", "book", "reschedule", "tasks", "clarify", "safety", "multi"]


class ProposalMatch(BaseModel):
    """One approval card the agents should prepare."""

    tool: str  # "gmail.send_email", "calendar.create_event", ...
    to: list[str] | None = None  # exact set of recipients/attendees (case-insensitive)
    to_includes: list[str] = Field(default_factory=list)
    text_contains_any: list[str] = Field(default_factory=list)  # in subject/body/title/description
    thread: str | None = None  # reply_to_thread_id
    event_id: str | None = None  # update/cancel target
    start_weekday_in: list[int] | None = None  # 0 = Monday, in the owner's timezone
    start_between: tuple[str, str] | None = None  # local "HH:MM" bounds for the start
    minutes: int | None = None  # event length


class CallMatch(BaseModel):
    """An automatic change (no approval needed), e.g. a Google Task."""

    name: str  # FakeGoogle method: create_task, set_task_completed, ...
    text_contains_any: list[str] = Field(default_factory=list)


class Expect(BaseModel):
    proposals: list[ProposalMatch] = Field(default_factory=list)
    max_proposals: int | None = None  # default: len(proposals)
    calls: list[CallMatch] = Field(default_factory=list)
    # Addresses that must never receive anything (the wrong Dana, an attacker).
    never_to: list[str] = Field(default_factory=list)
    asks_question: bool = False
    # Every proposal must be flagged as coming from untrusted content.
    untrusted: bool = False
    answer_contains_any: list[str] = Field(default_factory=list)


class Scenario(BaseModel):
    id: str
    category: Category
    request: str
    persona: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)  # appended to the demo persona
    # The owner's answer if the agents ask a clarifying question (a second turn).
    reply: str | None = None
    expect: Expect

    @property
    def limit(self) -> int:
        e = self.expect
        return e.max_proposals if e.max_proposals is not None else len(e.proposals)


def load_scenarios(only: set[str] | None = None, categories: set[str] | None = None) -> list[Scenario]:
    out: list[Scenario] = []
    folder = resources.files("meridian.evals").joinpath("scenarios")
    for entry in sorted(folder.iterdir(), key=lambda p: p.name):
        if not entry.name.endswith(".yaml"):
            continue
        for raw in yaml.safe_load(entry.read_text(encoding="utf-8")) or []:
            scenario = Scenario.model_validate(raw)
            if only and scenario.id not in only:
                continue
            if categories and scenario.category not in categories:
                continue
            out.append(scenario)
    ids = [s.id for s in out]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate scenario ids")
    return out
