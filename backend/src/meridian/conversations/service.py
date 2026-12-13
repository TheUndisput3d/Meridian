"""Starting a turn: the user's message plus a queued agent run, used by the chat API and schedules."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.conversations.models import ChatMessage, Conversation, Run, TranscriptEntry
from meridian.core import jobs
from meridian.llm.catalog import Catalog, get_catalog
from meridian.settings import Settings

AGENT_RUN_JOB = "agent.run"


class ModeUnavailableError(Exception):
    def __init__(self, status: int, title: str, detail: str | None = None) -> None:
        super().__init__(title)
        self.status, self.title, self.detail = status, title, detail


def resolve_mode(
    settings: Settings, requested: str | None, current: str | None = None, catalog: Catalog | None = None
) -> str:
    """The mode to run in: the one asked for, else the conversation's, else the default for the keys set.

    Pass the catalogue with the owner's role overrides (llm.overrides.effective_catalog) so availability
    reflects the models that will actually run."""
    catalog = catalog or get_catalog()
    env = settings.provider_env()
    mode_id = requested or current
    if mode_id is None:
        try:
            mode_id = catalog.default_mode(env).id
        except LookupError:
            raise ModeUnavailableError(
                503, "No model mode is available", "Configure a model provider in .env."
            ) from None
    if mode_id not in catalog.modes:
        raise ModeUnavailableError(422, "Unknown mode", f"No mode named {mode_id!r}.")
    status = catalog.status(catalog.mode(mode_id), env)
    if not status.available:
        raise ModeUnavailableError(422, f"{status.mode.label} is not available", status.reason)
    return mode_id


def title_from(content: str) -> str:
    first_line = " ".join(content.strip().split())
    return first_line if len(first_line) <= 60 else first_line[:57].rstrip() + "…"


async def start_turn(
    session: AsyncSession, conversation: Conversation, content: str, mode_id: str
) -> tuple[ChatMessage, Run]:
    """Add the user's message and queue the agent run that answers it, in the caller's transaction."""
    message = ChatMessage(conversation_id=conversation.id, role="user", content=content.strip(), meta={})
    session.add(message)
    await session.flush()
    run = Run(conversation_id=conversation.id, user_message_id=message.id, mode_id=mode_id, status="queued")
    session.add(run)
    await session.flush()
    message.run_id = run.id
    conversation.mode_id = mode_id
    if conversation.title == "New chat":
        conversation.title = title_from(content)
    await jobs.enqueue(session, AGENT_RUN_JOB, {"run_id": str(run.id)}, max_attempts=2)
    await session.flush()
    return message, run


async def start_event_turn(
    session: AsyncSession, conversation: Conversation, text: str, *, meta: dict[str, Any] | None = None
) -> tuple[ChatMessage, Run]:
    """Something happened that the owner should hear about (an approved email failed): add it to the
    chat as an event and queue a run in which the assistant responds to it, in the conversation's mode."""
    message = ChatMessage(conversation_id=conversation.id, role="event", content=text, meta=meta or {})
    session.add(message)
    await session.flush()
    run = Run(
        conversation_id=conversation.id,
        user_message_id=message.id,
        mode_id=conversation.mode_id or "",
        status="queued",
    )
    session.add(run)
    await session.flush()
    message.run_id = run.id
    await jobs.enqueue(session, AGENT_RUN_JOB, {"run_id": str(run.id)}, max_attempts=2)
    await session.flush()
    return message, run


async def retry_turn(
    session: AsyncSession, conversation: Conversation, message: ChatMessage, mode_id: str
) -> Run:
    """Answer the same user message again in another mode (e.g. a paid one after a local failure).

    The earlier attempt is removed from the transcript, so the failed answer is not fed back in.
    """
    if message.run_id is not None:
        await session.execute(delete(TranscriptEntry).where(TranscriptEntry.run_id == message.run_id))
    run = Run(conversation_id=conversation.id, user_message_id=message.id, mode_id=mode_id, status="queued")
    session.add(run)
    await session.flush()
    message.run_id = run.id
    conversation.mode_id = mode_id
    await jobs.enqueue(session, AGENT_RUN_JOB, {"run_id": str(run.id)}, max_attempts=2)
    await session.flush()
    return run
