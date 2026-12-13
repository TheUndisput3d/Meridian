"""Executes one agent run (the ``agent.run`` job): build the context, run the graph, record the outcome."""

from __future__ import annotations

import asyncio
import re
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
from meridian.agents.limits import LOCAL_LIMITS, Limits
from meridian.agents.runtime import run_turn
from meridian.agents.specs import prompt
from meridian.agents.tools import NoTools, RunScope, SeenAddresses, ToolBox
from meridian.agents.transcript import addresses, event_entry, quoted_addresses, turns, user_entry
from meridian.agents.transcript import cards as conversation_cards
from meridian.agents.transcript import turn_cards as cards_of_turn
from meridian.auth.models import User
from meridian.conversations.events import RunRecorder
from meridian.conversations.models import RUN_TERMINAL, ChatMessage, Run, RunEvent
from meridian.conversations.transcript import DbTranscript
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
# How much of the recent conversation the reviewer reads to judge a card against what was asked.
REVIEW_CONTEXT_CHARS = 2500


def recent_conversation(ctx: RunContext) -> str:
    """The last few things the owner and Meridian said, newest last, for the reviewer."""
    lines: list[str] = []
    for turn in reversed(turns(ctx.transcript.entries())):
        if turn.reply:
            lines.append(f"Meridian: {turn.reply}")
        if turn.user is not None:
            lines.append(f"Owner: {turn.user.data.get('text', '')}")
        if sum(len(line) for line in lines) > REVIEW_CONTEXT_CHARS:
            break
    text = "\n".join(reversed(lines))
    return text[-REVIEW_CONTEXT_CHARS:]


# Opens the tools for one run (an MCP host session) and closes them afterwards.
ToolBoxFactory = Callable[[RunScope], AbstractAsyncContextManager[ToolBox]]


@asynccontextmanager
async def no_tools(_: RunScope) -> AsyncIterator[ToolBox]:
    yield NoTools()


async def review_proposal(ctx: RunContext, proposal: Proposal, new: NewProposal) -> list[ReviewFlag]:
    """Code checks, then the mode's reviewer model, for one proposal (flags for its card)."""
    # Addresses count as known when the owner typed them anywhere in this conversation, or a trusted
    # tool (contacts, memory) returned them, in this turn or an earlier one.
    said, seen_elsewhere = addresses(ctx.transcript.entries(), addresses_in)
    known = new.known_addresses | said | addresses_in(ctx.owner_note)
    flags = review.check(
        proposal.kind,
        proposal.arguments,
        now=ctx.now,
        timezone=ctx.timezone,
        working_hours=ctx.working_hours,
        known=known,
        untrusted_seen=(new.untrusted_addresses | seen_elsewhere) - known,
        untrusted_sources=new.untrusted_sources,
    )

    async def call(request: ChatRequest) -> ChatResponse:
        return await ctx.call_model("reviewer", "reviewer", request)

    flags += await review.model_review(
        call,
        system=prompt("reviewer"),
        request=recent_conversation(ctx),
        owner_note=ctx.owner_note,
        now=date_guide(ctx.now, ctx.timezone),
        kind=proposal.kind,
        title=proposal.title,
        args=proposal.arguments,
        found=flags,
        beside=[card.title for card in await ctx.tools.waiting()],
    )
    if flags:
        await ctx.recorder.emit(
            "agent.note", {"agent": "reviewer", "text": f"{len(flags)} note(s) on: {proposal.title}"}
        )
    return flags


WORD = re.compile(r"\w+")


def conversation_addresses(ctx: RunContext) -> SeenAddresses:
    """The email addresses this conversation has seen, by where they came from.

    Usable for a card: written by the owner, returned by the owner's own data, named as the sender,
    recipient or guest of a message or event, named in a card update or the summary, remembered
    about the owner, or shown to the owner in an earlier reply (they have read it and carried on).
    Quoted: found only inside text someone else wrote. An address in neither set can only have
    been invented.
    """
    entries = ctx.transcript.entries()
    said, elsewhere = addresses(entries, addresses_in)
    quoted = quoted_addresses(entries)
    updates = {a for e in entries if e.kind == "event" for a in addresses_in(str(e.data.get("text", "")))}
    shown = {a for turn in turns(entries)[:-1] for a in addresses_in(turn.reply or "")}
    owner_said = {a for e in entries if e.kind == "user" for a in addresses_in(str(e.data.get("text", "")))}
    given = owner_said | updates | shown | addresses_in(ctx.transcript.summary) | addresses_in(ctx.owner_note)
    usable = said | (elsewhere - quoted) | given
    owners = " ".join(str(e.data.get("text", "")) for e in entries if e.kind == "user")
    words = frozenset(WORD.findall(owners.lower()))
    return SeenAddresses(usable=usable, quoted=quoted - usable, given=given, said=words)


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
        # Filled in once the run context exists (the tool box, and so the sink, is built first).
        contexts: list[RunContext] = []

        async def review(proposal: Proposal, new: NewProposal) -> list[ReviewFlag]:
            return await review_proposal(contexts[0], proposal, new) if contexts else []

        def seen_addresses() -> SeenAddresses:
            return conversation_addresses(contexts[0]) if contexts else SeenAddresses()

        def cards() -> dict[str, str]:
            return conversation_cards(contexts[0].transcript.entries()) if contexts else {}

        def turn_cards() -> set[str]:
            return cards_of_turn(contexts[0].transcript.entries()) if contexts else set()

        try:
            scope = RunScope(
                run_id=run_id,
                conversation_id=conversation_id,
                emit=recorder.emit,
                review=review,
                seen_addresses=seen_addresses,
                cards=cards,
                turn_cards=turn_cards,
            )
            async with self.toolbox(scope) as tools:
                await self._execute(
                    job,
                    run_id,
                    mode_id,
                    conversation_id,
                    user_message_id,
                    recorder,
                    tools,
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
        contexts: list[RunContext] | None = None,
    ) -> None:
        async with self.db.session() as session:
            catalog = self.catalog.with_overrides(await overrides.load(session))
        mode = catalog.mode(mode_id)
        transcript, request = await self._open_transcript(conversation_id, run_id, user_message_id)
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
            # Meridian has one owner: the account created at setup.
            account_name = await session.scalar(select(User.display_name).order_by(User.created_at).limit(1))
            owner_note = await memory.owner_note(session, account_name=account_name or "")
        # One clock for the agents and the calendar: the calendar's own timezone when it can be
        # asked, else the owner's setting.
        timezone = await tools.clock_zone() or profile.timezone or self.settings.owner_timezone
        ctx = RunContext(
            gateway=gateway,
            recorder=recorder,
            tools=tools,
            limits=limits,
            now=datetime.now(UTC).replace(microsecond=0),
            timezone=timezone,
            owner_note=owner_note,
            working_hours=(profile.working_start, profile.working_end),
            transcript=transcript,
            run=str(run_id),
            request=request,
            check_cancelled=check_cancelled,
        )
        if contexts is not None:
            contexts.append(ctx)
        await recorder.emit("run.started", _mode_info(mode))
        try:
            async with asyncio.timeout(limits.run_deadline_seconds):
                answer = await run_turn(ctx)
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

    async def _open_transcript(
        self, conversation_id: uuid.UUID, run_id: uuid.UUID, trigger_id: uuid.UUID
    ) -> tuple[DbTranscript, str]:
        """The conversation's transcript, ending with what this run answers: the owner's message, or
        the event that started it. Returns it with the owner's message ("" for an event)."""
        async with self.db.session() as session:
            trigger = await session.get(ChatMessage, trigger_id)
            if trigger is None:
                raise PermanentJobError("The message this run answers is gone")
            role, content = trigger.role, trigger.content
        transcript = await DbTranscript.open(self.db, conversation_id, run_id)
        # A second attempt at the same run starts over: drop what the first attempt recorded.
        await transcript.forget_run(keep_user=role == "user")
        entries = transcript.entries()
        if role == "user":
            if not any(e.kind == "user" and e.run == str(run_id) for e in entries):
                await transcript.add(user_entry(content))
            return transcript, content
        # An event started the run. It must be the last thing in the transcript for the agents to
        # answer it; if the conversation moved on since, it is noted again at the end.
        if not entries or entries[-1].kind != "event":
            await transcript.add(event_entry(content))
        return transcript, ""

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
        "models": {role: b.model.label for role, b in mode.roles.items()},
    }
