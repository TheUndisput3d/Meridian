"""Hard limits on agent work, enforced in code (never left to the model)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    orchestrator_turns: int = 5
    specialist_steps: int = 8
    delegations_per_turn: int = 4
    tool_result_chars: int = 12_000
    orchestrator_max_tokens: int = 4096
    specialist_max_tokens: int = 2048
    run_deadline_seconds: float = 240.0


# Local models: more wall-clock time, a few fewer steps (search, search, read, answer fits in 6).
LOCAL_LIMITS = Limits(specialist_steps=6, delegations_per_turn=3, run_deadline_seconds=600.0)
