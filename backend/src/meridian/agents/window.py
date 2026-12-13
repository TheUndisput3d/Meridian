"""What a model sees: a view of the transcript, fitted to its context window.

The transcript is complete; the view is built fresh for every model call and must fit the window of
the model that reads it (prompt plus reply plus tool definitions). The server never gets a prompt it
would have to cut on its own.

The view is laid out so that it only ever grows at the end:

1. A summary of the oldest part of a long conversation (written by the model when turns roll off).
2. Finished turns, oldest first: the owner's message, a record of what the agents did, the reply.
3. The current turn: the owner's message, what other agents already did and wrote for it, then the
   active agent's own tool calls and results.

A stable beginning matters for speed as well as quality: model servers keep the processed prompt and
only read what is new (a local model reads about 130 tokens a second, so re-reading costs seconds).

How results age: the active agent sees its own results in full. Once a turn is finished its record
keeps every call and every card in full, but a result read from elsewhere shrinks to a short note,
since the agent can call the tool again. Content written by other people (emails, pages) is not
carried into later turns at all.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from meridian.agents.tools import WaitingCard
from meridian.agents.transcript import Entry, Turn
from meridian.llm.types import Message, ToolResult, ToolSpec

# A message is passed on by calling the agent itself: "mail_agent", "tasks_agent".
AGENT_TOOL = "_agent"
# The router's way to say that no agent is needed any more for this message.
NOTHING_LEFT = "nothing_left"
SUMMARY_OPEN = "[Summary of the earlier part of this conversation, written by Meridian]"
RECORD_OPEN = "[What Meridian did for this message. A record kept by the app, not written by the owner.]"
UPDATE_OPEN = "[Updates from the Meridian app since the last message]"
CLOSE = "[End]"
NO_REPLY = "(No reply was given: the run stopped before it finished.)"
# How much of a finished turn's trusted lookup stays in its record.
# Room for the content of the cards that are waiting, shared between them.
WAITING_CHARS = 4000
KEPT_RESULT_CHARS = 400
KEPT_ARGUMENT_CHARS = 300
# A shortened result inside the active agent's own work, when room runs out.
SHRUNK_RESULT_CHARS = 300
# When finished turns no longer fit, roll off enough to be back at this share of the room, so the
# start of the view then stays put for many turns.
ROLL_TO = 0.5
MIN_CHARS_PER_TOKEN = 2.0
MAX_CHARS_PER_TOKEN = 4.5
START_CHARS_PER_TOKEN = 3.0


@dataclass
class TokenGauge:
    """Estimates tokens from characters, corrected by what the model server actually counted."""

    chars_per_token: float = START_CHARS_PER_TOKEN

    def tokens(self, chars: int) -> int:
        return math.ceil(chars / self.chars_per_token)

    def chars(self, tokens: int) -> int:
        return int(tokens * self.chars_per_token)

    def observe(self, chars: int, tokens: int) -> None:
        """A request of ``chars`` characters was counted as ``tokens`` prompt tokens."""
        if tokens < 200 or chars <= 0:
            return  # too small to learn from
        # Lean 10% towards "more tokens than it looks", so an estimate errs on the safe side.
        seen = (chars / tokens) * 0.9
        self.chars_per_token = min(MAX_CHARS_PER_TOKEN, max(MIN_CHARS_PER_TOKEN, seen))


def request_chars(system: str, messages: list[Message], tools: list[ToolSpec]) -> int:
    return len(system) + sum(message_chars(m) for m in messages) + tools_chars(tools)


def tools_chars(tools: list[ToolSpec]) -> int:
    return sum(len(t.name) + len(t.description) + len(json.dumps(t.input_schema)) + 40 for t in tools)


def message_chars(message: Message) -> int:
    calls = sum(
        len(c.name) + len(json.dumps(c.arguments, ensure_ascii=False)) + 20 for c in message.tool_calls
    )
    results = sum(len(r.content) + 20 for r in message.tool_results)
    return len(message.text) + calls + results + 8


# --------------------------------------------------------------------------- rendering


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _results_by_call(work: list[Entry]) -> dict[str, dict[str, Any]]:
    return {
        str(result.get("id")): result
        for entry in work
        if entry.kind == "tools"
        for result in entry.data.get("results", [])
    }


def passes_on(name: str) -> bool:
    """Whether a call only passes the message to other agents (MCP tools are named server__tool)."""
    return name == NOTHING_LEFT or (name.endswith(AGENT_TOOL) and "__" not in name)


def record_lines(work: list[Entry], *, full: bool, notes: bool | None = None) -> list[str]:
    """One line per tool call: who called what, with which arguments, and what came of it.

    ``full`` keeps whole results (work done earlier in the turn that is still being answered).
    Otherwise cards and calls stay whole, lookups shrink and content written by other people is
    dropped. ``notes`` adds what each agent wrote when it finished its part (by default when
    ``full``); in a finished turn that is the reply, the assistant message that follows.
    """
    results = _results_by_call(work)
    notes = full if notes is None else notes
    lines = []
    # The agent whose calls are being listed, how many it has made, and whether any of them
    # created a card or changed something.
    working, used, made = "", 0, False
    for entry in work:
        if entry.kind != "assistant":
            continue
        if entry.agent != working:
            working, used, made = entry.agent, 0, False
        text = str(entry.data.get("text", "")).strip()
        if notes and text and not entry.data.get("calls"):
            if not used and entry.agent not in ("router", "front"):
                # Said as a fact, because the sentence that follows can claim otherwise: an agent
                # that had called nothing wrote that a reminder was created, and was believed.
                lines.append(
                    f"- {entry.agent} agent used none of its tools: nothing was looked up, created or "
                    "changed by it."
                )
            elif not made and entry.agent not in ("router", "front"):
                # The same for an agent that only read: asked for a reminder, the tasks agent
                # listed the tasks, wrote that it had created one, and the router ticked it off.
                lines.append(
                    f"- {entry.agent} agent's calls only looked things up: nothing was created or "
                    "changed by it."
                )
            lines.append(f"- {entry.agent} agent finished its part and wrote to the owner: {text}")
        for call in entry.data.get("calls", []):
            name = str(call.get("name", ""))
            if passes_on(name):
                continue
            used += 1
            result = results.get(str(call.get("id")), {})
            content = str(result.get("content", ""))
            arguments = _compact(call.get("arguments") or {})
            card = result.get("card")
            made = made or bool(card or result.get("changed"))
            if result.get("error"):
                outcome = f"failed: {content[:KEPT_RESULT_CHARS]}"
            elif card:
                outcome = (
                    f"card {card} created for the owner to approve (a proposal: nothing is sent or "
                    "booked by it until they do)"
                )
            elif full:
                outcome = content
            elif result.get("untrusted"):
                outcome = (
                    f"returned {len(content)} characters written by other people "
                    "(not kept here; call the tool again to read it)"
                )
            elif len(content) > KEPT_RESULT_CHARS:
                outcome = f"{content[:KEPT_RESULT_CHARS]}… (shortened; call the tool again for all of it)"
            else:
                outcome = content or "(no output)"
            if not card and not full and len(arguments) > KEPT_ARGUMENT_CHARS:
                arguments = arguments[:KEPT_ARGUMENT_CHARS] + "…"
            lines.append(f"- {entry.agent} agent called {name} {arguments} -> {outcome}")
    return lines


def _block(opening: str, lines: list[str]) -> str:
    return "\n".join([opening, *lines, CLOSE])


def _stamp(entry: Entry | None, zone: ZoneInfo) -> str:
    if entry is None or entry.at is None:
        return ""
    return f"[Sent {entry.at.astimezone(zone):%a %d %b %Y, %H:%M}]"


def _owner_part(turn: Turn, zone: ZoneInfo) -> list[str]:
    parts = []
    if turn.events:
        parts.append(_block(UPDATE_OPEN, [f"- {e.data.get('text', '')}" for e in turn.events]))
    if turn.user is not None:
        stamp = _stamp(turn.user, zone)
        parts.append(
            f"{stamp}\n{turn.user.data.get('text', '')}" if stamp else str(turn.user.data.get("text", ""))
        )
    return parts


def first_sentence(text: str) -> str:
    return text.split(". ")[0].rstrip(".") + "."


def unavailable_note(agents: list[tuple[str, str]]) -> str:
    """What cannot be done for this message, as a fact from the app, for the agent that tells the
    owner. It is only shown when the message was meant for an agent that cannot work: stated on
    every turn, a small model applied it to agents that were there, and told the owner that mail was
    unavailable when only web search was."""
    lines = [
        f"- the {title[0].lower()}{title[1:]}: {first_sentence(description)}" for title, description in agents
    ]
    return (
        "[From the Meridian app: this message needs an agent that is NOT available right now:\n"
        + "\n".join(lines)
        + "\nIts part of the owner's accounts is not connected or cannot be reached, and no other "
        "agent can do its work. That part of the message cannot be done now. Tell the owner so "
        "plainly, and that nothing was sent, booked or changed. They can check the connection under "
        "Settings.]"
    )


def waiting_note(cards: list[WaitingCard]) -> str:
    """The cards waiting for the owner's approval at this moment, from the app's own state.

    The record of each turn says which cards were created, and later updates say what became of
    them, but what is waiting *now* had to be worked out from those. Asked "what is waiting for my
    approval?", an agent described a version of an email that existed only in the chat; asked to
    "make it shorter", it rewrote the text in the chat and left the card as it was.
    """
    if not cards:
        return "[From the Meridian app: no card is waiting for the owner's approval right now.]"
    each = max(WAITING_CHARS // len(cards), 300)
    lines = []
    for card in cards:
        content = card.content if len(card.content) <= each else card.content[:each] + "… (shortened)"
        lines.append(f"- {card.ref}, created by the {card.agent} agent with {card.tool}: {content}")
    return _block(
        "[From the Meridian app: the cards waiting for the owner's approval right now, as they stand. "
        "Nothing in them has been sent, booked or changed. When the owner asks to change something "
        "that is in one of them, the card is what has to change.]",
        lines,
    )


def settled_messages(turn: Turn, zone: ZoneInfo) -> list[Message]:
    """A finished turn: the owner's side (with the record of the work), then the reply."""
    parts = _owner_part(turn, zone)
    lines = record_lines(turn.work, full=False)
    if lines:
        parts.append(_block(RECORD_OPEN, lines))
    return [
        Message.user("\n\n".join(parts)),
        Message(role="assistant", text=turn.reply or NO_REPLY),
    ]


def current_message(
    turn: Turn,
    zone: ZoneInfo,
    *,
    date_note: str,
    earlier_work: list[Entry],
    joined: bool = False,
    again: bool = False,
    review: bool = False,
    unavailable: list[tuple[str, str]] | None = None,
    waiting: list[WaitingCard] | None = None,
) -> Message:
    """The owner's side of the turn being answered.

    ``earlier_work``: what was already done for this message before the active agent took over.
    ``joined``: other agents worked on the message before the active one was brought in.
    ``again``: the active agent itself worked on the message before, and got it back.
    ``review``: the reader is the router, deciding whether anything in the message is still open.
    It gets the record in its short form: who did what and what came of it, without the content
    other people wrote.
    ``unavailable``: agents this message needs and that cannot be used right now, each with what it
    does. The reader is the one who tells the owner.
    ``waiting``: the cards waiting for approval right now ([] when the conversation has cards and
    none is waiting; None when it never had one).
    """
    parts = _owner_part(turn, zone)
    if turn.user is None and turn.events:
        parts.append(
            "[From the Meridian app: the owner has not written anything new. This turn is about the "
            "update above, which they have not been told about yet. Tell them what happened, why (the "
            "error in plain words) and what they or you can do next. Prepare a new card only if it "
            "changes what made the old one fail: the same card again fails the same way.]"
        )
    parts.append(f"[Date and time]\n{date_note}\n{CLOSE}")
    if waiting is not None:
        parts.append(waiting_note(waiting))
    if unavailable:
        parts.append(unavailable_note(unavailable))
    lines = record_lines(earlier_work, full=not review, notes=True)
    if lines:
        parts.append(_block(RECORD_OPEN, lines))
    if review:
        parts.append(
            "[From the Meridian app: the record above is what Meridian's agents have done for this "
            "message so far. Your thought is now a short checklist and nothing else: each piece of "
            "work the owner's message asks for, followed by the call in the record that did it, or by "
            '"open" if the record has no such call. Only calls count. What an agent wrote to the owner '
            "is not work: an email, a meeting or a reminder without its call in the record does not "
            "exist, whatever was written. How well a piece was done is that agent's business, not "
            "yours. If a piece "
            "is open, and no agent asked the owner something that has to be answered first, call the "
            f"agent whose work that piece is. If no piece is open, use `{NOTHING_LEFT}`: the owner "
            "then gets what the last agent wrote.]"
        )
    elif again:
        parts.append(
            "[From the Meridian app: the record above includes your own earlier work on this "
            "message. The front desk went through it and gave the message back to you: a piece of "
            "your work has no call in the record, so it has not happened, whatever was written to "
            "the owner. Do that piece now with your tools. Then write to the owner about all of it, "
            "from what the record shows was really done. What was written before is replaced by "
            "what you write.]"
        )
    elif joined:
        parts.append(
            "[From the Meridian app: the record above is what other agents did for this message. You "
            "were brought in because a piece of the message needs your tools: that piece is still to "
            "do, whatever the others wrote. When you are done you write to the owner about all of it: "
            "your own piece, and what the record shows the others did and found (the answer to "
            "anything the owner asked, the cards they prepared, which wait for approval and are not "
            "sent or booked yet, any question they had). What they wrote is "
            "replaced by what you write, so nothing the owner asked for may be missing from it.]"
        )
    return Message.user("\n\n".join(parts))


def with_summary(messages: list[Message], summary: str) -> list[Message]:
    """Put the summary of rolled-off turns in front (inside the first message, to keep turns alternating)."""
    if not summary.strip() or not messages:
        return messages
    first = messages[0]
    block = f"{SUMMARY_OPEN}\n{summary.strip()}\n{CLOSE}"
    return [replace(first, text=f"{block}\n\n{first.text}"), *messages[1:]]


# --------------------------------------------------------------------------- fitting


def turn_chars(turn: Turn, zone: ZoneInfo) -> int:
    return sum(message_chars(m) for m in settled_messages(turn, zone))


def roll_point(sizes: list[int], room_chars: int) -> int:
    """How many of the oldest finished turns must roll off into the summary (0 when all fit).

    When they don't fit, enough roll off to get back to ``ROLL_TO`` of the room: rolling changes the
    start of the view, so it should happen rarely, not a little on every turn.
    """
    if sum(sizes) <= room_chars:
        return 0
    target = room_chars * ROLL_TO
    kept = 0
    keep_from = len(sizes)
    for index in range(len(sizes) - 1, -1, -1):
        if kept + sizes[index] > target:
            break
        kept += sizes[index]
        keep_from = index
    return keep_from


def shrink_stint(stint: list[Message], excess_chars: int) -> list[Message]:
    """Shorten the oldest tool results in the active agent's own work until ``excess_chars`` are
    saved. The newest results are never touched: they are what the agent is about to use."""
    if excess_chars <= 0:
        return stint
    out = list(stint)
    last = max((i for i, m in enumerate(out) if m.tool_results), default=-1)
    for index, message in enumerate(out):
        if excess_chars <= 0 or index >= last:
            break
        if not message.tool_results:
            continue
        results = []
        for result in message.tool_results:
            if excess_chars > 0 and len(result.content) > SHRUNK_RESULT_CHARS + 120:
                short = (
                    f"{result.content[:SHRUNK_RESULT_CHARS]}… [shortened to save room: this was "
                    f"{len(result.content)} characters; call the tool again if you need all of it]"
                )
                excess_chars -= len(result.content) - len(short)
                result = ToolResult(result.call_id, short, result.is_error)
            results.append(result)
        out[index] = replace(message, tool_results=results)
    return out


def cap_result(content: str, room_chars: int) -> str:
    """Bound one new tool result to the room it may take, saying so when it is cut."""
    if len(content) <= room_chars:
        return content
    room = max(room_chars, 200)
    return (
        f"{content[:room]}\n[Cut here: this result is {len(content)} characters and {room} fit. "
        "Ask for less at a time (fewer results, one thread) to see the rest.]"
    )


def zone_of(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except Exception:
        return ZoneInfo("UTC")


def stamp_now(now: datetime, zone: ZoneInfo) -> str:
    return f"{now.astimezone(zone):%a %d %b %Y, %H:%M}"
