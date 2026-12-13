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
from meridian.actions.sink import cannot_withdraw
from meridian.agents.context import RunContext
from meridian.agents.limits import LOCAL_LIMITS, Limits
from meridian.agents.runner import conversation_addresses, review_proposal
from meridian.agents.runtime import run_turn
from meridian.agents.specs import SPECIALISTS
from meridian.agents.tools import RunScope
from meridian.agents.transcript import MemoryTranscript, assistant_entry, tools_entry, turn_cards, user_entry
from meridian.agents.transcript import cards as conversation_cards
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

    async def emit(self, type_: str, data: dict[str, Any] | None = None) -> None:
        self.items.append((type_, data or {}))

    async def text(self, delta: str, *, stream: str = "answer") -> None:
        pass

    async def flush(self) -> None:
        pass


# The simulated installation: a Google account and nothing else. The memory, knowledge and
# research agents are not part of it (a scenario's ``without`` takes one of these four away).
EVAL_AGENTS = frozenset({"people", "mail", "calendar", "tasks"})


class EvalSink:
    """Builds and reviews proposals like a run does, and keeps them in memory."""

    def __init__(self, scope: RunScope) -> None:
        self.scope = scope
        self.proposals: list[ProposalOut] = []
        self.recorded: list[dict[str, Any]] = []
        # Ids of cards that belong to the scenario's earlier turns, not to the turn under test.
        self.earlier: set[str] = set()

    async def propose(self, new: NewProposal, *, earlier: bool = False) -> ProposalOut:
        new.run_id, new.conversation_id = self.scope.run_id, self.scope.conversation_id
        new.context = {**new.context, "ref": f"c{len(self.proposals) + 1}"}
        proposal = build(new)
        proposal.status = "pending"
        proposal.created_at = datetime.now(UTC)
        if self.scope.review is not None and not earlier:
            flags = await self.scope.review(proposal, new)
            proposal.review = [f.model_dump() for f in flags]
        out = ProposalOut.of(proposal)
        self.proposals.append(out)
        if earlier:
            self.earlier.add(str(out.context["ref"]))
        else:
            await self.scope.emit("proposal.created", out.model_dump(mode="json"))
        return out

    async def withdraw(self, ref: str) -> str | None:
        found = next((p for p in self.proposals if p.context.get("ref") == ref), None)
        refused = cannot_withdraw(ref, found.status if found else None)
        if refused or found is None:
            return refused
        found.status = "replaced"
        return None

    async def waiting(self) -> list[ProposalOut]:
        return [p for p in self.proposals if p.status == "pending"]

    def new_cards(self) -> list[ProposalOut]:
        """Cards from the turn under test that are still waiting for the owner."""
        return [
            p for p in self.proposals if p.context.get("ref") not in self.earlier and p.status == "pending"
        ]

    def earlier_replaced(self) -> bool | None:
        old = [p for p in self.proposals if p.context.get("ref") in self.earlier]
        return any(p.status == "replaced" for p in old) if old else None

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

# Unrelated small talk, used to make a conversation longer than the model's window.
FILLER = [
    ("What's a good name for a houseplant?", "How about Fernando for a fern, or Spike for a cactus."),
    (
        "Give me a fun fact about octopuses.",
        "An octopus has three hearts, and two of them stop when it swims.",
    ),
    (
        "How long should I boil an egg for a soft yolk?",
        "About six minutes from boiling, then into cold water.",
    ),
    (
        "What's the difference between a crocodile and an alligator?",
        "Alligators have a wide U-shaped snout; crocodiles have a narrow V-shaped one and show their "
        "lower teeth.",
    ),
    ("Suggest a film for a rainy Sunday.", "Paddington 2: warm, funny, and impossible to dislike."),
    (
        "Why is the sky blue?",
        "Air scatters short blue wavelengths of sunlight more than the longer red ones.",
    ),
    (
        "What's a quick stretch for a stiff neck?",
        "Drop your ear towards each shoulder for twenty seconds, slowly, without lifting the shoulder.",
    ),
    ("Give me a word for 'very tired'.", "Exhausted, or if you want something stronger, drained."),
]


async def seed_history(
    scenario: Scenario, transcript: MemoryTranscript, sink: EvalSink, host: MCPHost
) -> None:
    """Put the scenario's earlier turns into the transcript, creating the cards they mention."""
    pairs: list[tuple[str, str, list[Any]]] = [(t.user, t.assistant, t.work) for t in scenario.history]
    for index in range(scenario.filler_turns):
        question, answer = FILLER[index % len(FILLER)]
        pairs.append((f"{question} (question {index + 1})", f"{answer} That was answer {index + 1}.", []))
    for number, (said, replied, work) in enumerate(pairs, 1):
        transcript.run = f"earlier-{number}"
        await transcript.add(user_entry(said))
        for step, item in enumerate(work, 1):
            server, _, tool = item.tool.partition(".")
            hosted = next(t for t in host.tools(server) if t.tool.name == tool)
            card = await sink.propose(
                NewProposal(
                    agent=item.agent,
                    server=server,
                    tool=tool,
                    arguments=dict(item.arguments),
                    input_schema=hosted.tool.input_schema,
                ),
                earlier=True,
            )
            call_id = f"earlier-{number}-{step}"
            name = f"{server}__{tool}"
            await transcript.add(
                assistant_entry(item.agent, "", [{"id": call_id, "name": name, "arguments": item.arguments}])
            )
            await transcript.add(
                tools_entry(
                    item.agent,
                    [
                        {
                            "id": call_id,
                            "name": name,
                            "content": f"Card {card.context['ref']} created: {card.title}.",
                            "error": False,
                            "untrusted": False,
                            "card": card.context["ref"],
                        }
                    ],
                )
            )
        await transcript.add(assistant_entry("front" if not work else work[-1].agent, replied, []))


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

    servers = {
        name: server
        for name, server in build_servers(source, ApprovalVerifier(None)).items()
        if name not in scenario.without
    }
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
    transcript = MemoryTranscript()
    try:
        async with MCPHost(configs, in_process=servers) as host:
            await seed_history(scenario, transcript, sink, host)

            def tool_box() -> MCPToolBox:
                return MCPToolBox(
                    host,
                    ASSIGNMENTS,
                    actions=sink,
                    seen_addresses=lambda: conversation_addresses(holder[0]),
                    cards=lambda: conversation_cards(holder[0].transcript.entries()),
                    turn_cards=lambda: turn_cards(holder[0].transcript.entries()),
                )

            ctx = RunContext(
                gateway=gateway,
                recorder=events,
                tools=tool_box(),
                limits=LOCAL_LIMITS if not mode.paid else Limits(),
                now=EVAL_NOW,
                timezone=persona["owner"]["timezone"],
                working_hours=WORKING_HOURS,
                owner_note=(
                    f"Name: {persona['owner']['name']}\nEmail: {persona['owner']['email']}\n"
                    f"Working hours: {WORKING_HOURS[0]}-{WORKING_HOURS[1]}; "
                    "default meeting length: 30 minutes"
                ),
                transcript=transcript,
                agents=EVAL_AGENTS,
            )
            holder.append(ctx)
            for said in (scenario.request, scenario.reply):
                if said is None:
                    break
                if turns and (sink.new_cards() or not asks_question(answer)):
                    break  # the reply is only for a clarifying question
                turns += 1
                if turns > 1:
                    # As in the app, where each run has its own tool box: what one turn looked up
                    # reaches the next through the transcript, not through the tool box's notes.
                    ctx.tools = tool_box()
                transcript.run = ctx.run = f"turn-{turns}"
                ctx.request = said
                await transcript.add(user_entry(said))
                answer = await run_turn(ctx, first=scenario.starts_at if turns == 1 else None)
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
        scenario,
        sink.new_cards(),
        google.calls,
        answer,
        turns,
        timezone=persona["owner"]["timezone"],
        earlier_replaced=sink.earlier_replaced(),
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
            for p in sink.new_cards()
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
