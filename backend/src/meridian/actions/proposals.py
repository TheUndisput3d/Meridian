"""Creating proposals from intercepted tool calls, and the owner's decisions on them.

A proposal is the exact tool call the agent wanted to make, normalised (every parameter present, the
defaults filled in) and hashed. The owner approves that exact version; an edit makes a new version with
a new hash, so an approval can never apply to arguments the owner did not see.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.actions.models import Proposal
from meridian.actions.review import ReviewFlag
from meridian.conversations.transcript import add_event, card_content, card_label
from meridian.core import jobs
from meridian.core.models import utcnow
from meridian.google.mime import InvalidMessage, check_address
from meridian.mcp_servers.approval import TOKEN_ARGUMENT, arguments_hash

EXECUTE_JOB = "action.execute"
PROPOSAL_TTL = timedelta(hours=24)
ADDRESS_FIELDS = ("to", "cc", "attendees")


class ProposalError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _nullable(spec: dict[str, Any]) -> bool:
    types = spec.get("type")
    if types == "null" or (isinstance(types, list) and "null" in types):
        return True
    return any(_nullable(option) for option in spec.get("anyOf", []))


def normalise(arguments: dict[str, Any], input_schema: dict[str, Any]) -> dict[str, Any]:
    """Every parameter the tool declares, with defaults filled in; unknown keys and the token dropped.

    Models often send null for an optional parameter; when the parameter does not accept null, that
    means "not given", so the default is used (otherwise the approved call would fail validation).
    """
    properties: dict[str, Any] = input_schema.get("properties", {})
    out: dict[str, Any] = {}
    for name, spec in properties.items():
        if name == TOKEN_ARGUMENT:
            continue
        value = arguments.get(name)
        out[name] = spec.get("default") if value is None and not _nullable(spec) else value
    return out


def _when(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value)).strftime("%a %d %b, %H:%M")
    except ValueError:
        return str(value or "")


def describe(server: str, tool: str, args: dict[str, Any]) -> tuple[str, str]:
    """(kind, one-line title) for the card and the activity log."""
    key = f"{server}.{tool}"
    if key == "gmail.send_email":
        to = ", ".join(args.get("to") or []) or "nobody"
        return "email", f"Email to {to}: {args.get('subject', '')}"[:300]
    if key == "calendar.create_event":
        return "event", f"New event: {args.get('title', '')} · {_when(args.get('start'))}"[:300]
    if key == "calendar.update_event":
        return "event_update", f"Change event {args.get('event_id', '')}"[:300]
    if key == "calendar.cancel_event":
        return "event_cancel", f"Cancel event {args.get('event_id', '')}"[:300]
    if key == "tasks.delete_task":
        return "task_delete", f"Delete task {args.get('task_id', '')}"[:300]
    return "action", f"{server}: {tool}"[:300]


class ProposalOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID | None
    run_id: uuid.UUID | None
    agent: str
    server: str
    tool: str
    kind: str
    title: str
    arguments: dict[str, Any]
    arguments_hash: str
    version: int
    context: dict[str, Any]
    untrusted_origin: bool
    origin_note: str
    review: list[ReviewFlag] = []
    status: Literal[
        "pending",
        "approved",
        "executing",
        "succeeded",
        "failed",
        "unknown",
        "rejected",
        "expired",
        "replaced",
    ]
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    decided_at: datetime | None
    executed_at: datetime | None

    @classmethod
    def of(cls, p: Proposal) -> ProposalOut:
        return cls.model_validate(p, from_attributes=True)


@dataclass
class NewProposal:
    agent: str
    server: str
    tool: str
    arguments: dict[str, Any]
    input_schema: dict[str, Any]
    conversation_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    untrusted_sources: set[str] = field(default_factory=set)
    context: dict[str, Any] = field(default_factory=dict)
    # Email addresses seen in this run: from the owner, memory or trusted tools, and only in
    # content written by others (for the reviewer's recipient check).
    known_addresses: set[str] = field(default_factory=set)
    untrusted_addresses: set[str] = field(default_factory=set)


def build(new: NewProposal) -> Proposal:
    args = normalise(new.arguments, new.input_schema)
    kind, title = describe(new.server, new.tool, args)
    sources = sorted(new.untrusted_sources)
    return Proposal(
        id=uuid.uuid4(),
        conversation_id=new.conversation_id,
        run_id=new.run_id,
        agent=new.agent,
        server=new.server,
        tool=new.tool,
        kind=kind,
        title=title,
        arguments=args,
        arguments_hash=arguments_hash(new.server, new.tool, args),
        version=1,
        context=new.context,
        untrusted_origin=bool(sources),
        origin_note=f"Drafted after reading content from {', '.join(sources)}." if sources else "",
        status="pending",
        review=[],
    )


async def _locked(session: AsyncSession, proposal_id: uuid.UUID) -> Proposal:
    proposal = await session.scalar(select(Proposal).where(Proposal.id == proposal_id).with_for_update())
    if proposal is None:
        raise ProposalError(404, "Proposal not found")
    return proposal


def _check_current(proposal: Proposal, version: int, expected_hash: str | None = None) -> None:
    if proposal.status != "pending":
        raise ProposalError(409, f"This proposal is already {proposal.status}")
    if proposal.created_at < datetime.now(UTC) - PROPOSAL_TTL:
        proposal.status = "expired"
        raise ProposalError(409, "This proposal expired; ask Meridian again")
    if proposal.version != version or (
        expected_hash is not None and proposal.arguments_hash != expected_hash
    ):
        raise ProposalError(409, "The proposal changed since you looked at it; review it again")


async def approve(
    session: AsyncSession, proposal_id: uuid.UUID, *, version: int, expected_hash: str
) -> Proposal:
    """Approve the exact version the owner saw, and queue its execution in the same transaction."""
    proposal = await _locked(session, proposal_id)
    _check_current(proposal, version, expected_hash)
    proposal.status = "approved"
    proposal.decided_at = proposal.updated_at = utcnow()
    await jobs.enqueue(session, EXECUTE_JOB, {"proposal_id": str(proposal.id)}, max_attempts=5)
    return proposal


async def reject(session: AsyncSession, proposal_id: uuid.UUID, *, version: int) -> Proposal:
    proposal = await _locked(session, proposal_id)
    _check_current(proposal, version)
    proposal.status = "rejected"
    proposal.decided_at = proposal.updated_at = utcnow()
    await add_event(
        session,
        proposal.conversation_id,
        f"{card_label(proposal.context, proposal.title)} was cancelled by the owner. "
        "Nothing was sent or changed.",
    )
    return proposal


def _check_edit(current: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    unknown = set(changes) - set(current)
    if unknown:
        raise ProposalError(422, f"Unknown fields: {', '.join(sorted(unknown))}")
    merged = {**current, **changes}
    for name, value in changes.items():
        before = current[name]
        if name in ADDRESS_FIELDS:
            if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                raise ProposalError(422, f"{name} must be a list of email addresses")
            try:
                merged[name] = [check_address(v) for v in value or []] if value is not None else None
            except InvalidMessage as error:
                raise ProposalError(422, str(error)) from error
        elif before is not None and value is not None and type(value) is not type(before):
            raise ProposalError(422, f"{name} has the wrong type")
    if "to" in merged and not merged["to"]:
        raise ProposalError(422, "An email needs at least one recipient")
    return merged


async def edit(
    session: AsyncSession, proposal_id: uuid.UUID, *, version: int, changes: dict[str, Any]
) -> Proposal:
    """The owner changed fields on the card: a new version with a new hash, still pending."""
    proposal = await _locked(session, proposal_id)
    _check_current(proposal, version)
    args = _check_edit(proposal.arguments, changes)
    if args == proposal.arguments:
        return proposal
    proposal.arguments = args
    proposal.arguments_hash = arguments_hash(proposal.server, proposal.tool, args)
    proposal.kind, proposal.title = describe(proposal.server, proposal.tool, args)
    proposal.version += 1
    proposal.updated_at = utcnow()
    await add_event(
        session,
        proposal.conversation_id,
        f"The owner edited {card_label(proposal.context, proposal.title)} themselves. It is still waiting "
        f"for their approval and now reads: {card_content(args)}",
    )
    return proposal
