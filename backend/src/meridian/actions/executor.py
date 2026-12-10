"""Carries out approved proposals: exactly the approved call, at most once in effect.

1. Lock the proposal and check it is approved (or being retried); count the attempt.
2. Mint an approval token over the exact arguments and call the MCP tool through the hub.
3. Record the outcome on the proposal and in the action log.

If the outcome is unknown (the hub or Google could not be reached mid-call), the job is retried. That
is safe because the servers derive idempotency keys from the proposal: a send carries a Message-ID that
is looked up in Gmail before sending again, and an event uses the proposal id as its event id.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.actions.models import ActionLog, Proposal
from meridian.conversations.models import Conversation
from meridian.conversations.service import start_event_turn
from meridian.conversations.transcript import add_event, card_label
from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob
from meridian.core.logging import get_logger
from meridian.core.models import utcnow
from meridian.core.worker import PermanentJobError
from meridian.mcp_host.hub_client import HubCallError, HubClient
from meridian.mcp_servers.approval import TOKEN_ARGUMENT, mint
from meridian.workflows.followups import start_followup

log = get_logger(__name__)
FINAL = ("succeeded", "failed", "rejected", "expired")


class OutcomeUnknownError(Exception):
    """The call may or may not have happened; the job retries and the server reconciles."""


def _detail(result: dict[str, Any] | None) -> dict[str, Any]:
    """Ids and links only: never bodies."""
    if not result:
        return {}
    keep = {"status", "message_id", "thread_id", "gmail_link"}
    detail = {k: v for k, v in result.items() if k in keep}
    event = result.get("event")
    if isinstance(event, dict):
        detail["event"] = {k: event.get(k) for k in ("id", "title", "start", "end", "html_link", "meet_link")}
    return detail


async def _tell_conversation(
    session: AsyncSession, proposal: Proposal, outcome: str, error: str | None
) -> None:
    """Put the outcome into the conversation's transcript. When the action did not go through, also
    start a turn, so the assistant tells the owner what happened and what can be done about it."""
    if proposal.conversation_id is None:
        return
    label = card_label(proposal.context, proposal.title)
    if outcome == "succeeded":
        await add_event(
            session, proposal.conversation_id, f"{label} was approved by the owner and carried out."
        )
        return
    if outcome == "failed":
        text = (
            f"{label} was approved by the owner, but it failed and nothing was sent or changed. "
            f"The error: {error}"
        )
    else:
        text = (
            f"{label} was approved by the owner, but Meridian could not confirm whether it went through. "
            f"The error: {error}"
        )
    await add_event(session, proposal.conversation_id, text)
    conversation = await session.get(Conversation, proposal.conversation_id)
    if conversation is not None and conversation.mode_id:
        await start_event_turn(
            session, conversation, text, meta={"kind": f"action_{outcome}", "proposal_id": str(proposal.id)}
        )


class External(Protocol):
    def handles(self, server: str) -> bool: ...

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class ActionExecutor:
    def __init__(
        self, db: Database, hub: HubClient, signing_key: str | None, external: External | None = None
    ) -> None:
        self.db = db
        self.hub = hub
        self.signing_key = signing_key
        # Calls to the owner's bring-your-own MCP servers (no approval token, no automatic retries).
        self.external = external

    async def __call__(self, job: ClaimedJob) -> None:
        try:
            proposal_id = uuid.UUID(job.payload["proposal_id"])
        except (KeyError, ValueError) as bad:
            raise PermanentJobError(f"Bad payload: {job.payload}") from bad

        async with self.db.session() as session:
            proposal = await session.scalar(
                select(Proposal).where(Proposal.id == proposal_id).with_for_update()
            )
            if proposal is None:
                raise PermanentJobError(f"Proposal {proposal_id} not found")
            if proposal.status not in ("approved", "executing", "unknown"):
                return  # already finished, or never approved: a duplicate delivery does nothing
            if not self.signing_key:
                proposal.status, proposal.error = (
                    "failed",
                    "Actions are disabled: APPROVAL_SIGNING_KEY is not set.",
                )
                proposal.updated_at = utcnow()
                await _tell_conversation(session, proposal, "failed", proposal.error)
                return
            proposal.status = "executing"
            proposal.attempts += 1
            proposal.updated_at = utcnow()
            attempt, server, tool = proposal.attempts, proposal.server, proposal.tool
            arguments = dict(proposal.arguments)

        token = mint(
            self.signing_key,
            proposal_id=proposal_id,
            attempt=attempt,
            server=server,
            tool=tool,
            arguments=arguments,
        )
        result: dict[str, Any] | None = None
        error: str | None = None
        external = self.external is not None and self.external.handles(server)
        try:
            if external:
                assert self.external is not None
                result = await self.external.call(server, tool, arguments)
            else:
                result = await self.hub.call(server, tool, {**arguments, TOKEN_ARGUMENT: token})
            outcome = "succeeded"
        except HubCallError as failure:
            error = str(failure)
            outcome = "unknown" if failure.unreachable else "failed"

        # First-party servers make retries safe (Message-ID, event id); third-party ones can't promise
        # that, so an unknown outcome there waits for the owner to check and retry by hand.
        retry = outcome == "unknown" and not external and job.attempts < job.max_attempts
        async with self.db.session() as session:
            proposal = await session.get(Proposal, proposal_id, with_for_update=True)
            assert proposal is not None
            proposal.status = outcome
            proposal.result = result
            proposal.error = error
            proposal.updated_at = utcnow()
            if outcome == "succeeded":
                proposal.executed_at = utcnow()
                if result and (server, tool) == ("gmail", "send_email"):
                    start_followup(session, proposal, result)
            if not retry:
                await _tell_conversation(session, proposal, outcome, error)
                session.add(
                    ActionLog(
                        proposal_id=proposal.id,
                        conversation_id=proposal.conversation_id,
                        server=server,
                        tool=tool,
                        title=proposal.title,
                        outcome=outcome,
                        detail=_detail(result) | ({"error": error} if error else {}),
                        approved=True,
                    )
                )
        log.info("action.executed", proposal_id=str(proposal_id), tool=f"{server}.{tool}", outcome=outcome)
        if retry:
            raise OutcomeUnknownError(error or "outcome unknown")
