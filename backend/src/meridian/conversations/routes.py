"""Chat API: conversations, sending a message (which starts an agent run), and run event streams."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select

from meridian.actions.models import Proposal
from meridian.actions.proposals import ProposalOut
from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.conversations.events import EventHub, Subscription, events_after
from meridian.conversations.models import RUN_TERMINAL, ChatMessage, Conversation, Run
from meridian.conversations.service import ModeUnavailableError, resolve_mode, retry_turn, start_turn
from meridian.core.errors import AppError
from meridian.llm.overrides import effective_catalog

router = APIRouter(prefix="/api", tags=["chat"])

KEEPALIVE_SECONDS = 15.0


class ModeOut(BaseModel):
    id: str
    label: str
    group: str
    description: str
    paid: bool
    available: bool
    unavailable_reason: str | None
    models: dict[str, str]


class ModesOut(BaseModel):
    default: str | None
    modes: list[ModeOut]


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    mode_id: str | None
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    # "event": something that happened outside a turn and that the assistant then answers (an
    # approved action failed). The app shows it as a line between messages, not as a bubble.
    role: Literal["user", "assistant", "event"]
    content: str
    run_id: uuid.UUID | None
    meta: dict[str, Any]
    created_at: datetime


class RunOut(BaseModel):
    id: uuid.UUID
    status: str
    mode_id: str
    error: str | None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    active_run: RunOut | None
    # Actions proposed in this conversation, newest last; cards attach to messages by run_id.
    proposals: list[ProposalOut] = []


class CreateConversation(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class SendMessage(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)
    mode_id: str | None = None


class SendResult(BaseModel):
    message: MessageOut
    run: RunOut


def _conv(c: Conversation) -> ConversationOut:
    return ConversationOut(
        id=c.id, title=c.title, mode_id=c.mode_id, created_at=c.created_at, updated_at=c.updated_at
    )


def _msg(m: ChatMessage) -> MessageOut:
    return MessageOut.model_validate(
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "run_id": m.run_id,
            "meta": m.meta or {},
            "created_at": m.created_at,
        }
    )


def _run(r: Run) -> RunOut:
    return RunOut(id=r.id, status=r.status, mode_id=r.mode_id, error=r.error)


@router.get("/modes", response_model=ModesOut)
async def list_modes(_: CurrentUser, settings: AppSettings, db: DbSession) -> ModesOut:
    catalog = await effective_catalog(db)
    env = settings.provider_env()
    try:
        default: str | None = catalog.default_mode(env).id
    except LookupError:
        default = None
    modes = [
        ModeOut(
            id=s.mode.id,
            label=s.mode.label,
            group=s.mode.group,
            description=s.mode.description,
            paid=s.mode.paid,
            available=s.available,
            unavailable_reason=s.reason,
            models={role: b.model.label for role, b in s.mode.roles.items()},
        )
        for s in catalog.statuses(env)
    ]
    return ModesOut(default=default, modes=modes)


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    _: CurrentUser, db: DbSession, limit: int = Query(50, le=200)
) -> list[ConversationOut]:
    rows = await db.scalars(select(Conversation).order_by(desc(Conversation.updated_at)).limit(limit))
    return [_conv(c) for c in rows]


@router.post("/conversations", response_model=ConversationOut, status_code=201)
async def create_conversation(body: CreateConversation, _: CurrentUser, db: DbSession) -> ConversationOut:
    conversation = Conversation(title=body.title or "New chat")
    db.add(conversation)
    await db.flush()
    await db.refresh(conversation)
    return _conv(conversation)


async def _get_conversation(db: DbSession, conversation_id: uuid.UUID) -> Conversation:
    conversation = await db.get(Conversation, conversation_id)
    if conversation is None:
        raise AppError(404, "Conversation not found")
    return conversation


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: uuid.UUID, _: CurrentUser, db: DbSession) -> ConversationDetail:
    conversation = await _get_conversation(db, conversation_id)
    messages = await db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at)
    )
    active = await db.scalar(
        select(Run)
        .where(Run.conversation_id == conversation_id, Run.status.in_(["queued", "running"]))
        .order_by(desc(Run.created_at))
        .limit(1)
    )
    proposals = await db.scalars(
        select(Proposal).where(Proposal.conversation_id == conversation_id).order_by(Proposal.created_at)
    )
    return ConversationDetail(
        **_conv(conversation).model_dump(),
        messages=[_msg(m) for m in messages],
        active_run=_run(active) if active else None,
        proposals=[ProposalOut.of(p) for p in proposals],
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: uuid.UUID, _: CurrentUser, db: DbSession) -> None:
    await db.execute(delete(Conversation).where(Conversation.id == conversation_id))


async def _busy(db: DbSession, conversation_id: uuid.UUID) -> bool:
    run_id = await db.scalar(
        select(Run.id)
        .where(Run.conversation_id == conversation_id, Run.status.in_(["queued", "running"]))
        .limit(1)
    )
    return run_id is not None


@router.post("/conversations/{conversation_id}/messages", response_model=SendResult, status_code=202)
async def send_message(
    conversation_id: uuid.UUID, body: SendMessage, _: CurrentUser, db: DbSession, settings: AppSettings
) -> SendResult:
    conversation = await _get_conversation(db, conversation_id)
    if await _busy(db, conversation_id):
        raise AppError(
            409, "Still working on the previous message", "Wait for it to finish or stop it first."
        )

    try:
        mode_id = resolve_mode(settings, body.mode_id, conversation.mode_id, await effective_catalog(db))
    except ModeUnavailableError as error:
        raise AppError(error.status, error.title, error.detail) from None
    message, run = await start_turn(db, conversation, body.content, mode_id)
    await db.refresh(message)
    return SendResult(message=_msg(message), run=_run(run))


class RetryTurn(BaseModel):
    mode_id: str


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/retry", response_model=RunOut, status_code=202
)
async def retry_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    body: RetryTurn,
    _: CurrentUser,
    db: DbSession,
    settings: AppSettings,
) -> RunOut:
    """Answer the latest user message again in another mode."""
    conversation = await _get_conversation(db, conversation_id)
    latest = await db.scalar(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at.desc())
        .limit(1)
    )
    if latest is None or latest.id != message_id:
        raise AppError(409, "Only the latest message can be retried")
    if await _busy(db, conversation_id):
        raise AppError(
            409, "Still working on the previous message", "Wait for it to finish or stop it first."
        )
    try:
        mode_id = resolve_mode(settings, body.mode_id, conversation.mode_id, await effective_catalog(db))
    except ModeUnavailableError as error:
        raise AppError(error.status, error.title, error.detail) from None
    return _run(await retry_turn(db, conversation, latest, mode_id))


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run(run_id: uuid.UUID, _: CurrentUser, db: DbSession) -> RunOut:
    run = await db.get(Run, run_id)
    if run is None:
        raise AppError(404, "Run not found")
    if run.status not in RUN_TERMINAL:
        run.cancel_requested = True
    return _run(run)


@router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: uuid.UUID,
    request: Request,
    _: CurrentUser,
    db: DbSession,
    after: int = Query(0, ge=0),
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    if await db.get(Run, run_id) is None:
        raise AppError(404, "Run not found")
    cursor = max(after, int(last_event_id) if last_event_id and last_event_id.isdigit() else 0)
    database = request.app.state.database
    hub: EventHub = request.app.state.event_hub

    async def generate() -> AsyncIterator[str]:
        nonlocal cursor
        yield "retry: 2000\n\n"
        with hub.subscribe(run_id) as subscription:
            async for chunk in follow(subscription):
                yield chunk

    async def follow(subscription: Subscription) -> AsyncIterator[str]:
        nonlocal cursor
        while True:
            subscription.arm()
            events = await events_after(database, run_id, cursor)
            for event in events:
                cursor = event.seq
                yield f"id: {event.seq}\nevent: {event.type}\ndata: {json.dumps(event.data)}\n\n"
                if event.type in ("run.finished", "run.failed", "run.cancelled"):
                    return
            if events:
                continue
            if await request.is_disconnected():
                return
            async with database.session() as session:
                run = await session.get(Run, run_id)
            if run is None or (
                run.status in RUN_TERMINAL and not await events_after(database, run_id, cursor)
            ):
                return
            await subscription.wait(KEEPALIVE_SECONDS)
            yield ": keepalive\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
