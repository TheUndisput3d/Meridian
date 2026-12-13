"""Where the tool box sends proposals and logs the private changes it made automatically."""

from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy import func, select

from meridian.actions.models import ActionLog, Proposal
from meridian.actions.proposals import NewProposal, ProposalOut, build
from meridian.agents.tools import RunScope
from meridian.core.db import Database
from meridian.core.models import utcnow

STATUS_WORDS = {
    "approved": "approved and on its way",
    "executing": "on its way",
    "succeeded": "already carried out",
    "failed": "already tried, and it failed",
    "unknown": "already approved, with an unknown outcome",
    "rejected": "cancelled by the owner",
    "expired": "expired",
    "replaced": "already replaced",
}


def cannot_withdraw(ref: str, status: str | None) -> str | None:
    """Why card ``ref`` can't be replaced, or None when it is still waiting for approval."""
    if status is None:
        return f"There is no card {ref} in this conversation."
    if status != "pending":
        return f"Card {ref} can't be replaced: it is {STATUS_WORDS.get(status, status)}."
    return None


class ActionSink(Protocol):
    async def propose(self, new: NewProposal) -> ProposalOut:
        """Create the card. Its short id for the conversation ("c3") is ``context["ref"]``."""
        ...

    async def withdraw(self, ref: str) -> str | None:
        """Withdraw the waiting card ``ref`` because a new version follows. Returns the reason when
        that isn't possible (no such card, or it is no longer waiting), else None."""
        ...

    async def waiting(self) -> list[ProposalOut]:
        """The conversation's cards that are waiting for the owner's approval, oldest first."""
        ...

    async def record(
        self, *, server: str, tool: str, title: str, outcome: str, detail: dict[str, Any]
    ) -> None: ...


class DbActionSink:
    """Persists proposals for one run and announces them on the run's event stream."""

    def __init__(self, db: Database, scope: RunScope) -> None:
        self.db = db
        self.scope = scope

    async def propose(self, new: NewProposal) -> ProposalOut:
        new.run_id, new.conversation_id = self.scope.run_id, self.scope.conversation_id
        async with self.db.session() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(Proposal)
                .where(Proposal.conversation_id == self.scope.conversation_id)
            )
        new.context = {**new.context, "ref": f"c{int(count or 0) + 1}"}
        proposal = build(new)
        if self.scope.review is not None:
            flags = await self.scope.review(proposal, new)
            proposal.review = [f.model_dump() for f in flags]
        async with self.db.session() as session:
            session.add(proposal)
            await session.flush()
            out = ProposalOut.of(proposal)
        await self.scope.emit("proposal.created", out.model_dump(mode="json"))
        return out

    async def withdraw(self, ref: str) -> str | None:
        async with self.db.session() as session:
            proposal = await session.scalar(
                select(Proposal)
                .where(
                    Proposal.conversation_id == self.scope.conversation_id,
                    Proposal.context["ref"].astext == ref,
                )
                .with_for_update()
            )
            refused = cannot_withdraw(ref, proposal.status if proposal else None)
            if refused or proposal is None:
                return refused
            proposal.status = "replaced"
            proposal.decided_at = proposal.updated_at = utcnow()
            await session.flush()
            out = ProposalOut.of(proposal)
        await self.scope.emit("proposal.updated", out.model_dump(mode="json"))
        return None

    async def waiting(self) -> list[ProposalOut]:
        async with self.db.session() as session:
            rows = await session.scalars(
                select(Proposal)
                .where(
                    Proposal.conversation_id == self.scope.conversation_id,
                    Proposal.status == "pending",
                )
                .order_by(Proposal.created_at, Proposal.id)
            )
            return [ProposalOut.of(row) for row in rows]

    async def record(
        self, *, server: str, tool: str, title: str, outcome: str, detail: dict[str, Any]
    ) -> None:
        async with self.db.session() as session:
            session.add(
                ActionLog(
                    conversation_id=self.scope.conversation_id,
                    server=server,
                    tool=tool,
                    title=title[:300],
                    outcome=outcome,
                    detail=detail,
                    approved=False,
                )
            )
