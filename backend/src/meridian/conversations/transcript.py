"""The transcript in Postgres: the store behind ``agents.transcript.Transcript`` for real runs."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.agents.transcript import Entry, entry_text, event_entry
from meridian.conversations.models import Conversation, TranscriptEntry
from meridian.core.db import Database

# What ``search_conversation`` looks through: what was said and done. Raw tool results are left out,
# since they can hold text written by other people.
SEARCHED_KINDS = ("user", "assistant", "event")


def _entry(row: TranscriptEntry) -> Entry:
    return Entry(
        kind=row.kind,  # type: ignore[arg-type]
        data=dict(row.data),
        agent=row.agent,
        id=row.id,
        run=str(row.run_id) if row.run_id else "",
        at=row.created_at,
    )


async def add_event(session: AsyncSession, conversation_id: uuid.UUID | None, text: str) -> None:
    """Record something that happened to the conversation outside a turn (a card was sent, edited,
    cancelled, or failed). The agents see it at the start of the next turn."""
    if conversation_id is None:
        return
    entry = event_entry(text)
    session.add(
        TranscriptEntry(
            conversation_id=conversation_id, kind="event", agent="", data=entry.data, text=entry_text(entry)
        )
    )


def card_label(context: dict[str, Any] | None, title: str) -> str:
    ref = str((context or {}).get("ref") or "")
    return f"Card {ref} ({title})" if ref else f"The card “{title}”"


def card_content(arguments: dict[str, Any]) -> str:
    shown = {k: v for k, v in arguments.items() if v not in (None, "", [])}
    return json.dumps(shown, ensure_ascii=False, separators=(",", ":"), default=str)


class DbTranscript:
    def __init__(
        self,
        db: Database,
        conversation_id: uuid.UUID,
        run_id: uuid.UUID,
        entries: list[Entry],
        summary: str,
        upto: int,
    ) -> None:
        self.db = db
        self.conversation_id = conversation_id
        self.run_id = run_id
        self._entries = entries
        self.summary = summary
        self.summary_upto = upto

    @classmethod
    async def open(cls, db: Database, conversation_id: uuid.UUID, run_id: uuid.UUID) -> DbTranscript:
        async with db.session() as session:
            conversation = await session.get(Conversation, conversation_id)
            summary = conversation.summary if conversation else ""
            upto = int(conversation.summary_upto or 0) if conversation else 0
            rows = await session.scalars(
                select(TranscriptEntry)
                .where(TranscriptEntry.conversation_id == conversation_id, TranscriptEntry.id > upto)
                .order_by(TranscriptEntry.id)
            )
            entries = [_entry(row) for row in rows]
        return cls(db, conversation_id, run_id, entries, summary, upto)

    def entries(self) -> list[Entry]:
        return [e for e in self._entries if e.id > self.summary_upto]

    async def add(self, entry: Entry) -> Entry:
        async with self.db.session() as session:
            row = TranscriptEntry(
                conversation_id=self.conversation_id,
                run_id=None if entry.kind == "event" else self.run_id,
                kind=entry.kind,
                agent=entry.agent,
                data=entry.data,
                text=entry_text(entry),
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            stored = _entry(row)
        entry.id, entry.run, entry.at = stored.id, stored.run, stored.at
        self._entries.append(entry)
        return entry

    async def forget_run(self, *, keep_user: bool) -> None:
        """Drop what an earlier attempt of this same run recorded (its replies and tool calls)."""
        stale = [
            e for e in self._entries if e.run == str(self.run_id) and not (keep_user and e.kind == "user")
        ]
        if not stale:
            return
        async with self.db.session() as session:
            await session.execute(
                delete(TranscriptEntry).where(TranscriptEntry.id.in_([e.id for e in stale]))
            )
        gone = {e.id for e in stale}
        self._entries = [e for e in self._entries if e.id not in gone]

    async def set_summary(self, text: str, upto: int) -> None:
        async with self.db.session() as session:
            conversation = await session.get(Conversation, self.conversation_id)
            if conversation is not None:
                conversation.summary = text
                conversation.summary_upto = upto
        self.summary, self.summary_upto = text, upto

    async def search(self, query: str, limit: int = 5) -> list[Entry]:
        if not query.strip():
            return []
        document = func.to_tsvector("english", TranscriptEntry.text)
        wanted = func.websearch_to_tsquery("english", query)
        async with self.db.session() as session:
            rows = await session.scalars(
                select(TranscriptEntry)
                .where(
                    TranscriptEntry.conversation_id == self.conversation_id,
                    TranscriptEntry.kind.in_(SEARCHED_KINDS),
                    document.op("@@")(wanted),
                )
                .order_by(func.ts_rank(document, wanted).desc(), TranscriptEntry.id.desc())
                .limit(limit)
            )
            return [_entry(row) for row in rows]
