"""The owner's decisions on proposals, and the activity log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from meridian.actions import proposals as service
from meridian.actions.models import OPEN_STATUSES, ActionLog, Proposal
from meridian.actions.proposals import EXECUTE_JOB, ProposalError, ProposalOut
from meridian.api.deps import CurrentUser, DbSession
from meridian.core import jobs
from meridian.core.errors import AppError
from meridian.core.models import utcnow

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
    return [ActionOut.model_validate(r, from_attributes=True) for r in rows]
