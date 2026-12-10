"""Executes one agent run (the ``agent.run`` job): build the context, run the graph, record the outcome."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from meridian.actions import review
from meridian.actions.models import Proposal
from meridian.actions.proposals import NewProposal
from meridian.actions.review import ReviewFlag, addresses_in
from meridian.agents.clock import date_guide
from meridian.agents.context import RunContext
from meridian.agents.graph import opening_messages, run_graph
from meridian.agents.limits import LOCAL_LIMITS, Limits
from meridian.agents.specs import prompt
from meridian.agents.tools import NoTools, RunScope, ToolBox
from meridian.conversations.events import RunRecorder
from meridian.conversations.models import RUN_TERMINAL, ChatMessage, Run, RunEvent
from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob
from meridian.core.logging import get_logger
from meridian.core.worker import PermanentJobError
from meridian.llm import overrides
from meridian.llm.adapters.base import Adapter
from meridian.llm.budget import BudgetExceededError, Caps, LedgerMeter
from meridian.llm.catalog import Catalog, Mode
from meridian.llm.gateway import Gateway, PaidProviderNotAllowedError
from meridian.llm.models import UsageEntry
from meridian.llm.types import ChatRequest, ChatResponse, LLMError
from meridian.memory import service as memory
from meridian.settings import Settings

log = get_logger(__name__)
HISTORY_MESSAGES = 20

# Opens the tools for one run (an MCP host session) and closes them afterwards.
ToolBoxFactory = Callable[[RunScope], AbstractAsyncContextManager[ToolBox]]


@asynccontextmanager
async def no_tools(_: RunScope) -> AsyncIterator[ToolBox]:
    yield NoTools()


async def review_proposal(ctx: RunContext, proposal: Proposal, new: NewProposal) -> list[ReviewFlag]:
    """Code checks, then the mode's reviewer model, for one proposal (flags for its card)."""
    known = new.known_addresses | addresses_in(ctx.request) | addresses_in(ctx.owner_note)
    flags = review.check(
        proposal.kind,
        proposal.arguments,
        now=ctx.now,
        timezone=ctx.timezone,
        working_hours=ctx.working_hours,
        known=known,
        untrusted_seen=new.untrusted_addresses,
        untrusted_sources=new.untrusted_sources,
    )

    async def call(request: ChatRequest) -> ChatResponse:
        return await ctx.call_model("reviewer", "reviewer", request)

    flags += await review.model_review(
        call,
        system=prompt("reviewer"),
        request=ctx.request,
        owner_note=ctx.owner_note,
        now=date_guide(ctx.now, ctx.timezone),
        kind=proposal.kind,
        title=proposal.title,
        args=proposal.arguments,
        found=flags,
    )
    if flags:
        await ctx.recorder.emit(
            "agent.note", {"agent": "reviewer", "text": f"{len(flags)} note(s) on: {proposal.title}"}
        )
    return flags


class RunCancelledError(Exception):
    pass


class AgentRunner:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        catalog: Catalog,
        *,
        toolbox: ToolBoxFactory = no_tools,
        adapters: Mapping[str, Adapter] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.catalog = catalog
        self.toolbox = toolbox
        self.adapters = adapters
        self.env = env if env is not None else settings.provider_env()

    async def __call__(self, job: ClaimedJob) -> None:
        try:
            run_id = uuid.UUID(job.payload["run_id"])
        except (KeyError, ValueError) as error:
            raise PermanentJobError(f"Bad payload: {job.payload}") from error
        async with self.db.session() as session:
            run = await session.get(Run, run_id)
            if run is None:
                raise PermanentJobError(f"Run {run_id} not found")
            if run.status in RUN_TERMINAL:
                return  # duplicate delivery of a finished run
            run.status = "running"
            run.started_at = run.started_at or datetime.now(UTC)
            mode_id, conversation_id, user_message_id = run.mode_id, run.conversation_id, run.user_message_id

        recorder = RunRecorder(self.db, run_id)
        proposals: list[str] = []
        # Filled in once the run context exists (the tool box, and so the sink, is built first).
        contexts: list[RunContext] = []

        async def review(proposal: Proposal, new: NewProposal) -> list[ReviewFlag]:
            return await review_proposal(contexts[0], proposal, new) if contexts else []

        async def emit(type_: str, data: dict[str, Any] | None = None) -> None:
            if type_ == "proposal.created" and data:
                proposals.append(str(data.get("title", "")))
            await recorder.emit(type_, data)

        try:
            scope = RunScope(run_id=run_id, conversation_id=conversation_id, emit=emit, review=review)
            async with self.toolbox(scope) as tools:
                await self._execute(
                    job,
                    run_id,
                    mode_id,
                    conversation_id,
                    user_message_id,
                    recorder,
                    tools,
                    proposals,
                    contexts,
                )
        except Exception as error:
            # Unexpected failure: retry the job if attempts remain, otherwise fail the run visibly.
            if job.attempts >= job.max_attempts:
                await self._finish(
                    run_id, conversation_id, recorder, "failed", f"Internal error: {type(error).__name__}"
                )
            else:
                await recorder.emit("run.retrying", {"attempt": job.attempts})
            raise

    async def _execute(
        self,
        job: ClaimedJob,
        run_id: uuid.UUID,
        mode_id: str,
        conversation_id: uuid.UUID,
        user_message_id: uuid.UUID,
        recorder: RunRecorder,
        tools: ToolBox,
        proposals: list[str],
        contexts: list[RunContext] | None = None,
    ) -> None:
        async with self.db.session() as session:
            catalog = self.catalog.with_overrides(await overrides.load(session))
        mode = catalog.mode(mode_id)
        history, user_text = await self._history(conversation_id, user_message_id)
        caps = Caps(
            self.settings.budget_per_run_usd, self.settings.budget_daily_usd, self.settings.budget_monthly_usd
        )
        gateway = Gateway(
            catalog,
            mode,
            env=self.env,
            allow_paid=self.settings.allow_paid_models,
            adapters=self.adapters,
            meter=LedgerMeter(self.db, caps, run_id=run_id),
        )
        limits = LOCAL_LIMITS if not mode.paid else Limits()

        async def check_cancelled() -> None:
            async with self.db.session() as session:
                if await session.scalar(select(Run.cancel_requested).where(Run.id == run_id)):
                    raise RunCancelledError

        async with self.db.session() as session:
            profile = await memory.get_profile(session)
            owner_note = await memory.owner_note(session)
        ctx = RunContext(
            gateway=gateway,
            recorder=recorder,
            tools=tools,
            limits=limits,
            now=datetime.now(UTC).replace(microsecond=0),
            timezone=profile.timezone or self.settings.owner_timezone,
            owner_note=owner_note,
            working_hours=(profile.working_start, profile.working_end),
            proposals=proposals,
            check_cancelled=check_cancelled,
        )
        if contexts is not None:
            contexts.append(ctx)
        await recorder.emit("run.started", _mode_info(mode))
        try:
            async with asyncio.timeout(limits.run_deadline_seconds):
                answer = await run_graph(ctx, mode.strategy, opening_messages(ctx, history, user_text))
        except RunCancelledError:
            await self._finish(run_id, conversation_id, recorder, "cancelled", None, agents=ctx.agents_used)
            return
        except BudgetExceededError as error:
            await self._finish(
                run_id, conversation_id, recorder, "failed", str(error), kind="budget", agents=ctx.agents_used
            )
            return
        except PaidProviderNotAllowedError as error:
            await self._finish(run_id, conversation_id, recorder, "failed", str(error), kind="config")
            return
        except TimeoutError:
            message = f"Stopped after {int(limits.run_deadline_seconds)} seconds without finishing."
            await self._finish(
                run_id, conversation_id, recorder, "failed", message, kind="timeout", agents=ctx.agents_used
            )
            return
        except LLMError as error:
            kind = "model_unreachable" if error.retryable else "model_error"
            await self._finish(
                run_id, conversation_id, recorder, "failed", str(error), kind=kind, agents=ctx.agents_used
            )
            return
        await self._finish(
            run_id, conversation_id, recorder, "succeeded", None, answer=answer, agents=ctx.agents_used
        )

    async def _history(
        self, conversation_id: uuid.UUID, user_message_id: uuid.UUID
    ) -> tuple[list[tuple[str, str]], str]:
        async with self.db.session() as session:
            user_message = await session.get(ChatMessage, user_message_id)
            if user_message is None:
                raise PermanentJobError("User message is gone")
            rows = await session.scalars(
                select(ChatMessage)
                .where(
                    ChatMessage.conversation_id == conversation_id,
                    ChatMessage.created_at < user_message.created_at,
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(HISTORY_MESSAGES)
            )
            history = [(m.role, m.content) for m in reversed(list(rows))]
            return history, user_message.content

    async def _finish(
        self,
        run_id: uuid.UUID,
        conversation_id: uuid.UUID,
        recorder: RunRecorder,
        status: str,
        error: str | None,
        *,
        answer: str = "",
        kind: str | None = None,
        agents: dict[str, Any] | None = None,
    ) -> None:
        await recorder.flush()
        async with self.db.session() as session:
            usage = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(UsageEntry.input_tokens + UsageEntry.cache_read_tokens), 0),
                        func.coalesce(func.sum(UsageEntry.output_tokens), 0),
                        func.coalesce(func.sum(UsageEntry.cost_usd), 0),
                        func.count(),
                    ).where(UsageEntry.run_id == run_id)
                )
            ).one()
            run = await session.get(Run, run_id)
            assert run is not None
            agent_events = await session.scalars(
                select(RunEvent)
                .where(RunEvent.run_id == run_id, RunEvent.type.in_(TIMELINE_EVENTS))
                .order_by(RunEvent.seq)
            )
            meta: dict[str, Any] = {
                "timeline": build_timeline([(e.type, e.data) for e in agent_events]),
                "mode_id": run.mode_id,
                "agents": agents or {},
                "usage": {
                    "input_tokens": int(usage[0]),
                    "output_tokens": int(usage[1]),
                    "cost_usd": str(usage[2]),
                    "model_calls": int(usage[3]),
                },
                "duration_ms": int(
                    (datetime.now(UTC) - (run.started_at or datetime.now(UTC))).total_seconds() * 1000
                ),
            }
            if error:
                meta["error"] = {"message": error, "kind": kind}
            if status == "cancelled":
                meta["cancelled"] = True
            message = ChatMessage(
                conversation_id=conversation_id, role="assistant", content=answer, run_id=run_id, meta=meta
            )
            session.add(message)
            run.status = status
            run.error = error
            run.finished_at = datetime.now(UTC)
            await session.flush()
            message_id = str(message.id)
        await recorder.emit("message.completed", {"id": message_id, "content": answer, "meta": meta})
        terminal = {"succeeded": "run.finished", "failed": "run.failed", "cancelled": "run.cancelled"}[status]
        await recorder.emit(terminal, {"error": error, "kind": kind} if error else {})
        log.info("run.finished", run_id=str(run_id), status=status, kind=kind)


TIMELINE_EVENTS = ("agent.started", "agent.tool", "agent.finished")


def build_timeline(events: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Fold agent events into one entry per delegation, so a reloaded message keeps its timeline."""
    entries: dict[str, dict[str, Any]] = {}
    open_by_agent: dict[str, str] = {}
    for type_, data in events:
        if type_ == "agent.started":
            entries[data["call_id"]] = {"agent": data["agent"], "goal": data.get("goal", ""), "tools": []}
            open_by_agent[data["agent"]] = data["call_id"]
        elif type_ == "agent.tool" and data.get("agent") in open_by_agent:
            entries[open_by_agent[data["agent"]]]["tools"].append(data.get("tool", ""))
        elif type_ == "agent.finished" and data.get("call_id") in entries:
            entries[data["call_id"]].update(
                ok=data.get("ok", False),
                summary=data.get("summary", ""),
                ms=data.get("ms"),
                steps=data.get("steps"),
            )
    return list(entries.values())


def _mode_info(mode: Mode) -> dict[str, Any]:
    return {
        "mode": mode.id,
        "label": mode.label,
        "strategy": mode.strategy,
        "models": {role: b.model.label for role, b in mode.roles.items()},
    }
