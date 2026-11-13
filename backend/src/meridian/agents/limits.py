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


# Small local models are slower; give them more wall-clock time but fewer steps.
LOCAL_LIMITS = Limits(specialist_steps=4, delegations_per_turn=3, run_deadline_seconds=600.0)
