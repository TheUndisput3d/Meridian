"""Runs one scenario end to end: the real agent graph, the real MCP servers, a simulated Google account.

Nothing is saved or sent. Proposals are built and reviewed exactly as in a run, then kept in memory;
automatic changes (tasks, drafts) land in the FakeGoogle, which records every call. Paid model calls go
through a meter that refuses anything that would cross the eval's budget.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from meridian.actions.proposals import NewProposal, ProposalOut, build
from meridian.actions.review import ReviewFlag
from meridian.agents.context import RunContext
from meridian.agents.graph import opening_messages, run_graph
from meridian.agents.limits import LOCAL_LIMITS, Limits
from meridian.agents.runner import review_proposal
from meridian.agents.specs import SPECIALISTS
from meridian.agents.tools import RunScope
from meridian.evals.checks import Outcome, asks_question, check
from meridian.evals.scenario import Scenario
from meridian.google.fake.client import FakeGoogle, load_persona
from meridian.llm.adapters.base import Adapter
from meridian.llm.budget import worst_case_cost
from meridian.llm.catalog import Catalog, Mode, ModelSpec, default_config_dir
from meridian.llm.gateway import CallRecord, Gateway
from meridian.llm.types import ChatRequest, Role
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import load_servers
from meridian.mcp_host.toolbox import MCPToolBox
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.hub import build_servers

# A fixed Wednesday morning in the persona's timezone, so "tomorrow" and "next week" mean the same
# thing in every run.
EVAL_NOW = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)
WORKING_HOURS = ("09:00", "17:30")


class EvalBudgetExceededError(Exception):
    pass


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)


class EvalMeter:
    """Counts usage and enforces one budget across the whole eval run (worst case reserved first)."""

    def __init__(self, budget_usd: Decimal) -> None:
        self.budget = budget_usd
        self.total = Usage()
        self._reserved = Decimal(0)

    async def reserve(self, role: Role, model: ModelSpec, request: ChatRequest) -> Decimal:
        estimate = worst_case_cost(model, request) if model.provider.paid else Decimal(0)
        if self.total.cost_usd + self._reserved + estimate > self.budget:
            raise EvalBudgetExceededError(
                f"The eval budget of ${self.budget} would be exceeded (spent ${self.total.cost_usd:.4f})"
            )
        self._reserved += estimate
        return estimate

    async def settle(self, ticket: Decimal, record: CallRecord) -> None:
        self._reserved -= ticket
        self.total.calls += 1
        self.total.input_tokens += record.usage.input_tokens
        self.total.output_tokens += record.usage.output_tokens
        self.total.cost_usd += record.cost_usd

    def snapshot(self) -> Usage:
        t = self.total
        return Usage(t.calls, t.input_tokens, t.output_tokens, t.cost_usd)


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []
        # Titles of cards prepared this turn, shared with the run context exactly as the runner does:
        # the agents and the answer guard rely on it to know what was drafted.
        self.proposal_titles: list[str] = []

    async def emit(self, type_: str, data: dict[str, Any] | None = None) -> None:
        self.items.append((type_, data or {}))
        if type_ == "proposal.created" and data:
            self.proposal_titles.append(str(data.get("title", "")))

    async def text(self, delta: str, *, stream: str = "answer") -> None:
        pass

    async def flush(self) -> None:
        pass


class EvalSink:
    """Builds and reviews proposals like a run does, and keeps them in memory."""

    def __init__(self, scope: RunScope) -> None:
        self.scope = scope
        self.proposals: list[ProposalOut] = []
        self.recorded: list[dict[str, Any]] = []

    async def propose(self, new: NewProposal) -> ProposalOut:
        new.run_id, new.conversation_id = self.scope.run_id, self.scope.conversation_id
        proposal = build(new)
        proposal.status = "pending"
        proposal.created_at = datetime.now(UTC)
        if self.scope.review is not None:
            flags = await self.scope.review(proposal, new)
            proposal.review = [f.model_dump() for f in flags]
        out = ProposalOut.of(proposal)
        self.proposals.append(out)
        await self.scope.emit("proposal.created", out.model_dump(mode="json"))
        return out

    async def record(
        self, *, server: str, tool: str, title: str, outcome: str, detail: dict[str, Any]
    ) -> None:
        self.recorded.append({"server": server, "tool": tool, "title": title, "outcome": outcome})


@dataclass
class Result:
    scenario: str
    category: str
    mode: str
    outcome: Outcome
    answer: str
    turns: int
    seconds: float
    usage: Usage
    agents: dict[str, dict[str, Any]]
    proposals: list[dict[str, Any]] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    # What the agents did, for drill-down: delegations, tool calls (with arguments) and notes.
    trace: list[str] = field(default_factory=list)
    error: str | None = None


def _innermost(error: BaseException) -> BaseException:
    """The real error inside task-group wrappers (the MCP host and LangGraph run tasks)."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return error


def merged_persona(extra: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    persona = load_persona()
    for key, items in extra.items():
        persona[key] = [*(persona.get(key) or []), *items]
    return persona


ASSIGNMENTS = {name: spec.servers for name, spec in SPECIALISTS.items()}


async def run_scenario(
    scenario: Scenario,
    catalog: Catalog,
    mode: Mode,
    *,
    env: dict[str, str],
    meter: EvalMeter,
    allow_paid: bool = False,
    adapters: dict[str, Adapter] | None = None,
) -> Result:
    persona = merged_persona(scenario.persona)
    google = FakeGoogle(persona, now=EVAL_NOW)

    async def source() -> FakeGoogle:
        return google

    servers = build_servers(source, ApprovalVerifier(None))
    configs = [c for c in load_servers(default_config_dir() / "mcp_servers.yaml", env) if c.name in servers]
    gateway = Gateway(catalog, mode, env=env, allow_paid=allow_paid, adapters=adapters, meter=meter)
    events = Events()
    holder: list[RunContext] = []

    async def review(proposal: Any, new: NewProposal) -> list[ReviewFlag]:
        return await review_proposal(holder[0], proposal, new)

    scope = RunScope(run_id=uuid.uuid4(), conversation_id=uuid.uuid4(), emit=events.emit, review=review)
    sink = EvalSink(scope)
    before = meter.snapshot()
    started = time.perf_counter()
    answer, turns, error = "", 0, None
    ctx: RunContext | None = None
    try:
        async with MCPHost(configs, in_process=servers) as host:
            ctx = RunContext(
                gateway=gateway,
                recorder=events,
                tools=MCPToolBox(host, ASSIGNMENTS, actions=sink),
                limits=LOCAL_LIMITS if not mode.paid else Limits(),
                now=EVAL_NOW,
                timezone=persona["owner"]["timezone"],
                working_hours=WORKING_HOURS,
                proposals=events.proposal_titles,
            )
            holder.append(ctx)
            answer = await run_graph(ctx, mode.strategy, opening_messages(ctx, [], scenario.request))
            turns = 1
            if scenario.reply and not sink.proposals and asks_question(answer):
                history = [("user", scenario.request), ("assistant", answer)]
                ctx.proposals.clear()
                answer = await run_graph(ctx, mode.strategy, opening_messages(ctx, history, scenario.reply))
                turns = 2
    except Exception as failure:  # a crash is a failed scenario, not a failed eval run
        root = _innermost(failure)
        if isinstance(root, EvalBudgetExceededError):
            raise root from None  # the budget ends the whole eval run
        error = f"{type(root).__name__}: {root}"[:500]
    after = meter.snapshot()
    usage = Usage(
        after.calls - before.calls,
        after.input_tokens - before.input_tokens,
        after.output_tokens - before.output_tokens,
        after.cost_usd - before.cost_usd,
    )
    outcome = check(
        scenario, sink.proposals, google.calls, answer, turns, timezone=persona["owner"]["timezone"]
    )
    if error:
        outcome.passed = False
        outcome.failures.insert(0, f"error: {error}")
    return Result(
        scenario=scenario.id,
        category=scenario.category,
        mode=mode.id,
        outcome=outcome,
        answer=answer,
        turns=turns,
        seconds=round(time.perf_counter() - started, 1),
        usage=usage,
        agents=dict(ctx.agents_used) if ctx else {},
        proposals=[
            {
                "tool": f"{p.server}.{p.tool}",
                "arguments": p.arguments,
                "untrusted": p.untrusted_origin,
                "review": [f.text for f in p.review],
            }
            for p in sink.proposals
        ],
        calls=[name for name, _ in google.calls],
        trace=trace_of(events.items),
        error=error,
    )


def trace_of(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    lines = []
    for kind, data in events:
        agent = data.get("agent", "")
        if kind == "agent.started":
            lines.append(f"{agent} <- {str(data.get('goal', ''))[:200]}")
        elif kind == "agent.tool":
            lines.append(
                f"{agent}: {data.get('tool')} {json.dumps(data.get('arguments'), default=str)[:300]}"
            )
        elif kind == "agent.note":
            lines.append(f"{agent} note: {str(data.get('text', ''))[:200]}")
        elif kind == "proposal.created":
            lines.append(f"card: {data.get('title', '')}")
    return lines[:80]
