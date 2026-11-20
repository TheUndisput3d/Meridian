"""The owner's decisions on proposals, and the activity log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from meridian.actions import proposals as service
from meridian.actions.models import OPEN_STATUSES, ActionLog, Proposal
from meridian.actions.proposals import EXECUTE_JOB, ProposalError, ProposalOut
from meridian.actions.undo import undo_call
from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.core import jobs
from meridian.core.errors import AppError
from meridian.core.models import utcnow
from meridian.mcp_host.hub_client import HubCallError, HubClient
from meridian.mcp_servers.approval import TOKEN_ARGUMENT, mint

router = APIRouter(prefix="/api", tags=["actions"])


class Decision(BaseModel):
    version: int
    arguments_hash: str = Field(min_length=64, max_length=64)


class Rejection(BaseModel):
    version: int


class Edit(BaseModel):
    version: int
    changes: dict[str, Any]


class ActionOut(BaseModel):
    """One entry of the activity log; ``undoable`` says whether Undo is offered."""

    id: uuid.UUID
    proposal_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    server: str
    tool: str
    title: str
    outcome: str
    detail: dict[str, Any]
    approved: bool
    created_at: datetime
    undoable: bool = False

    @classmethod
    def of(cls, entry: ActionLog) -> ActionOut:
        out = cls.model_validate(entry, from_attributes=True)
        out.undoable = undo_call(entry) is not None
        return out


def _raise(error: ProposalError) -> AppError:
    return AppError(error.status, str(error))


@router.get("/proposals", response_model=list[ProposalOut])
async def list_proposals(
    db: DbSession,
    _: CurrentUser,
    status: Literal["open", "pending", "all"] = "open",
    conversation_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ProposalOut]:
    query = select(Proposal).order_by(Proposal.created_at.desc()).limit(limit)
    if status == "open":
        query = query.where(Proposal.status.in_(OPEN_STATUSES))
    elif status == "pending":
        query = query.where(Proposal.status == "pending")
    if conversation_id:
        query = query.where(Proposal.conversation_id == conversation_id)
    return [ProposalOut.of(p) for p in await db.scalars(query)]


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
async def get_proposal(db: DbSession, _: CurrentUser, proposal_id: uuid.UUID) -> ProposalOut:
    proposal = await db.get(Proposal, proposal_id)
    if proposal is None:
        raise AppError(404, "Proposal not found")
    return ProposalOut.of(proposal)


@router.post("/proposals/{proposal_id}/approve", response_model=ProposalOut)
async def approve_proposal(
    db: DbSession, _: CurrentUser, proposal_id: uuid.UUID, body: Decision
) -> ProposalOut:
    """Approve exactly the version (and arguments hash) shown to the owner; execution starts right away."""
    try:
        proposal = await service.approve(
            db, proposal_id, version=body.version, expected_hash=body.arguments_hash
        )
    except ProposalError as error:
        raise _raise(error) from error
    return ProposalOut.of(proposal)


@router.post("/proposals/{proposal_id}/reject", response_model=ProposalOut)
async def reject_proposal(
    db: DbSession, _: CurrentUser, proposal_id: uuid.UUID, body: Rejection
) -> ProposalOut:
    try:
        proposal = await service.reject(db, proposal_id, version=body.version)
    except ProposalError as error:
        raise _raise(error) from error
    return ProposalOut.of(proposal)


@router.patch("/proposals/{proposal_id}", response_model=ProposalOut)
async def edit_proposal(db: DbSession, _: CurrentUser, proposal_id: uuid.UUID, body: Edit) -> ProposalOut:
    try:
        proposal = await service.edit(db, proposal_id, version=body.version, changes=body.changes)
    except ProposalError as error:
        raise _raise(error) from error
    return ProposalOut.of(proposal)


@router.post("/proposals/{proposal_id}/retry", response_model=ProposalOut)
async def retry_proposal(db: DbSession, _: CurrentUser, proposal_id: uuid.UUID) -> ProposalOut:
    """Try a failed or uncertain action again. Safe: the servers will not send or create it twice."""
    proposal = await db.scalar(select(Proposal).where(Proposal.id == proposal_id).with_for_update())
    if proposal is None:
        raise AppError(404, "Proposal not found")
    if proposal.status not in ("failed", "unknown"):
        raise AppError(
            409, f"This proposal is {proposal.status}; only failed or uncertain actions can be retried"
        )
    proposal.status, proposal.error, proposal.updated_at = "approved", None, utcnow()
    await jobs.enqueue(db, EXECUTE_JOB, {"proposal_id": str(proposal.id)}, max_attempts=5)
    return ProposalOut.of(proposal)


@router.get("/activity", response_model=list[ActionOut])
async def activity(
    db: DbSession, _: CurrentUser, limit: Annotated[int, Query(ge=1, le=200)] = 100
) -> list[ActionOut]:
    rows = await db.scalars(select(ActionLog).order_by(ActionLog.created_at.desc()).limit(limit))
    return [ActionOut.of(r) for r in rows]


@router.post("/activity/{entry_id}/undo", response_model=ActionOut)
async def undo(
    request: Request, db: DbSession, _: CurrentUser, settings: AppSettings, entry_id: uuid.UUID
) -> ActionOut:
    """Reverse an automatic change. Pressing Undo is the owner's approval of the inverse call."""
    entry = await db.scalar(select(ActionLog).where(ActionLog.id == entry_id).with_for_update())
    if entry is None:
        raise AppError(404, "Activity entry not found")
    call = undo_call(entry)
    if call is None:
        raise AppError(409, "This change cannot be undone")
    arguments = dict(call.arguments)
    if call.tool == "delete_task":
        if settings.approval_signing_key is None:
            raise AppError(503, "Actions are disabled: APPROVAL_SIGNING_KEY is not set")
        arguments[TOKEN_ARGUMENT] = mint(
            settings.approval_signing_key.get_secret_value(),
            proposal_id=entry.id,
            attempt=1,
            server=call.server,
            tool=call.tool,
            arguments=call.arguments,
        )
    hub: HubClient = request.app.state.hub_client
    try:
        result = await hub.call(call.server, call.tool, arguments)
    except HubCallError as error:
        raise AppError(502, f"Undo failed: {error}") from error
    entry.detail = {**entry.detail, "undone": True}
    db.add(
        ActionLog(
            conversation_id=entry.conversation_id,
            server=call.server,
            tool=call.tool,
            title=call.title[:300],
            outcome="succeeded",
            detail={"undo_of": str(entry.id), "result": result},
            approved=True,
        )
    )
    return ActionOut.of(entry)
