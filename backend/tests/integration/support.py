"""Shared helpers for the action and workflow integration tests."""

import uuid

from sqlalchemy import select

from meridian.actions.models import Proposal
from meridian.actions.proposals import EXECUTE_JOB
from meridian.agents.specs import SPECIALISTS
from meridian.core.jobs import ClaimedJob

KEY = "a" * 48
ASSIGNMENTS = {name: spec.servers for name, spec in SPECIALISTS.items()}
SEND = {
    "reply_to_thread_id": "",
    "to": ["dana@acme.example"],
    "subject": "Running late",
    "body": "Ten minutes late. Alex",
}


async def proposals(db) -> list[Proposal]:
    async with db.session() as session:
        return list(await session.scalars(select(Proposal).order_by(Proposal.created_at)))


def job_for(proposal_id, attempts=1, max_attempts=5) -> ClaimedJob:
    return ClaimedJob(uuid.uuid4(), EXECUTE_JOB, {"proposal_id": str(proposal_id)}, attempts, max_attempts)


async def approved(api, toolbox, db, tool="gmail__send_email", agent="mail", args=None) -> Proposal:
    await toolbox.call(agent, tool, args or SEND)
    p = (await proposals(db))[-1]
    response = await api.post(
        f"/api/proposals/{p.id}/approve", json={"version": 1, "arguments_hash": p.arguments_hash}
    )
    assert response.status_code == 200, response.text
    return p
