"""Where the tool box sends proposals and logs the private changes it made automatically."""

from __future__ import annotations

from typing import Any, Protocol

from meridian.actions.models import ActionLog
from meridian.actions.proposals import NewProposal, ProposalOut, build
from meridian.agents.tools import RunScope
from meridian.core.db import Database


class ActionSink(Protocol):
    async def propose(self, new: NewProposal) -> ProposalOut: ...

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
