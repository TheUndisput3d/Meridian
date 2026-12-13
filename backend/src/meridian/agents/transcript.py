"""The shared transcript: everything that happened in a conversation, in order.

One transcript serves every agent. It holds the owner's messages, each agent's replies and tool
calls, what the tools returned, and what later happened to each card. Nothing is rewritten: what a
model sees on a given call is a *view* built from it (``agents/window.py``), fitted to that model's
context window. Trimming the view never loses anything, because the transcript keeps it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

Kind = Literal["user", "assistant", "tools", "event"]


@dataclass
class Entry:
    """One step.

    - ``user``: ``{"text"}``, the owner's message exactly as typed.
    - ``assistant``: ``{"text", "calls": [{"id", "name", "arguments"}]}``, one model reply by ``agent``.
    - ``tools``: ``{"results": [{"id", "name", "content", "error", "untrusted", "card"}]}``, the
      results of the calls in the assistant entry before it. ``card`` is the short id (``c1``) of the
      approval card the call created, if any.
    - ``event``: ``{"text"}``, something that happened outside a turn (a card was sent, edited,
      cancelled or failed).
    """

    kind: Kind
    data: dict[str, Any]
    agent: str = ""
    id: int = 0
    run: str = ""  # the run (turn) it belongs to; "" for events
    at: datetime | None = None


def user_entry(text: str) -> Entry:
    return Entry("user", {"text": text})


def assistant_entry(agent: str, text: str, calls: list[dict[str, Any]]) -> Entry:
    return Entry("assistant", {"text": text, "calls": calls}, agent=agent)


def tools_entry(agent: str, results: list[dict[str, Any]]) -> Entry:
    return Entry("tools", {"results": results}, agent=agent)


def event_entry(text: str) -> Entry:
    return Entry("event", {"text": text})


def entry_text(entry: Entry) -> str:
    """The entry as plain text (stored for ``search_conversation``)."""
    data = entry.data
    if entry.kind in ("user", "event"):
        return str(data.get("text", ""))
    if entry.kind == "assistant":
        calls = "\n".join(
            f"{c.get('name')} {json.dumps(c.get('arguments'), ensure_ascii=False)}"
            for c in data.get("calls", [])
        )
        return "\n".join(part for part in (str(data.get("text", "")), calls) if part)
    return "\n".join(f"{r.get('name')}: {r.get('content', '')}" for r in data.get("results", []))


class Transcript(Protocol):
    """Where a run reads and appends the conversation. Entries come back oldest first."""

    # The model-written summary of everything up to and including entry ``summary_upto``.
    summary: str
    summary_upto: int

    def entries(self) -> list[Entry]:
        """Entries after ``summary_upto``."""
        ...

    async def add(self, entry: Entry) -> Entry: ...

    async def set_summary(self, text: str, upto: int) -> None: ...

    async def search(self, query: str, limit: int = 5) -> list[Entry]:
        """Entries anywhere in the conversation that match ``query`` (also ones the summary covers)."""
        ...


class MemoryTranscript:
    """A transcript kept in memory (tests, evals)."""

    def __init__(self, entries: list[Entry] | None = None, *, run: str = "") -> None:
        self._all: list[Entry] = []
        self.summary = ""
        self.summary_upto = 0
        self.run = run
        for entry in entries or []:
            self._append(entry)

    def _append(self, entry: Entry) -> Entry:
        entry.id = len(self._all) + 1
        self._all.append(entry)
        return entry

    def entries(self) -> list[Entry]:
        return [e for e in self._all if e.id > self.summary_upto]

    async def add(self, entry: Entry) -> Entry:
        if entry.kind != "event" and not entry.run:
            entry.run = self.run
        return self._append(entry)

    async def set_summary(self, text: str, upto: int) -> None:
        self.summary, self.summary_upto = text, upto

    async def search(self, query: str, limit: int = 5) -> list[Entry]:
        terms = [t for t in query.lower().split() if t]
        scored = []
        for entry in self._all:
            text = entry_text(entry).lower()
            hits = sum(1 for t in terms if t in text)
            if hits:
                scored.append((hits, entry.id, entry))
        scored.sort(key=lambda item: (-item[0], -item[1]))
        return [entry for _, _, entry in scored[:limit]]


@dataclass
class Turn:
    """One owner message (or one event) and the work that answered it."""

    run: str
    events: list[Entry] = field(default_factory=list)  # card updates that arrived before it
    user: Entry | None = None  # None when an event started the turn
    work: list[Entry] = field(default_factory=list)  # assistant and tools entries, in order

    @property
    def said(self) -> list[tuple[str, str]]:
        """(agent, text) for what each agent wrote when it finished its part, in order. Text that
        came with tool calls was a preamble."""
        return [
            (entry.agent, text)
            for entry in self.work
            if entry.kind == "assistant"
            and not entry.data.get("calls")
            and (text := str(entry.data.get("text", "")).strip())
        ]

    @property
    def reply(self) -> str:
        """The reply the owner read: what the agent that worked last wrote. (Text from agents before
        it was a note for the next agent, and stays in the record.)"""
        said = self.said
        return said[-1][1] if said else ""

    @property
    def last_id(self) -> int:
        ids = [e.id for e in (*self.events, *self.work)] + ([self.user.id] if self.user else [])
        return max(ids, default=0)


def turns(entries: list[Entry]) -> list[Turn]:
    """Group entries into turns. Events attach to the turn that follows them; events with nothing
    after them form a last, open turn (the one an event-started run answers)."""
    out: list[Turn] = []
    pending: list[Entry] = []
    current: Turn | None = None
    for entry in entries:
        if entry.kind == "event":
            pending.append(entry)
            continue
        if current is None or entry.run != current.run or (entry.kind == "user" and current.user):
            current = Turn(run=entry.run, events=pending)
            pending = []
            out.append(current)
        if entry.kind == "user":
            current.user = entry
        else:
            current.work.append(entry)
    if pending:
        out.append(Turn(run="", events=pending))
    return out


def cards(entries: list[Entry]) -> dict[str, str]:
    """The cards created in the conversation: short id -> the tool that created it."""
    return {
        str(result["card"]): str(result.get("name", ""))
        for entry in entries
        if entry.kind == "tools"
        for result in entry.data.get("results", [])
        if result.get("card")
    }


def turn_cards(entries: list[Entry]) -> set[str]:
    """The short ids of the cards created so far in the turn being answered (the newest one)."""
    found = turns(entries)
    return set(cards(found[-1].work)) if found else set()


def addresses(entries: list[Entry], find: Any) -> tuple[set[str], set[str]]:
    """Email addresses seen in the conversation: (from the owner or trusted tools, only in content
    written by others). ``find`` extracts the addresses from a text."""
    trusted: set[str] = set()
    untrusted: set[str] = set()
    for entry in entries:
        if entry.kind == "user":
            trusted |= find(str(entry.data.get("text", "")))
        elif entry.kind == "tools":
            for result in entry.data.get("results", []):
                if result.get("error"):
                    continue
                found = find(str(result.get("content", "")))
                (untrusted if result.get("untrusted") else trusted).update(found)
    return trusted, untrusted - trusted


def quoted_addresses(entries: list[Entry]) -> set[str]:
    """Addresses that tool results held only inside text other people wrote (a body, a description,
    a page), as recorded when the tool was called."""
    return {
        str(address).lower()
        for entry in entries
        if entry.kind == "tools"
        for result in entry.data.get("results", [])
        if not result.get("error")
        for address in result.get("quoted") or []
    }
