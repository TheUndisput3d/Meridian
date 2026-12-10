"""Hard limits on agent work, enforced in code (never left to the model)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    # Model calls in one turn, across every agent that works on it (the router's included).
    turn_calls: int = 20
    # Changes from one working agent to the next in one turn.
    hand_overs: int = 4
    # The most one tool result may take, even when the window has more room.
    tool_result_chars: int = 12_000
    # Tokens kept free for each reply (a reply includes the arguments of any tool call it makes).
    reply_tokens: int = 4096
    # The most that is sent to a model in one request. Models with very large windows are held to
    # this, so a long conversation does not grow the cost of every call without bound.
    view_tokens: int = 60_000
    run_deadline_seconds: float = 240.0


# Local models: more wall-clock time, fewer calls, and a smaller reply reserve so more of the
# window is left for the conversation.
LOCAL_LIMITS = Limits(turn_calls=14, hand_overs=3, reply_tokens=1536, run_deadline_seconds=600.0)
