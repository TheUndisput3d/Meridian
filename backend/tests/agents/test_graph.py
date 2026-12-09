"""Agent graph tests: a scripted model and in-memory tools, no network."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest

from meridian.agents.context import RunContext
from meridian.agents.graph import opening_messages, run_graph
from meridian.agents.limits import Limits
from meridian.agents.tools import NoTools, StaticToolBox
from meridian.llm.adapters.fake import ScriptedLLM, Step
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.gateway import Gateway
from meridian.llm.types import ChatRequest, ToolSpec

KEYS = {"ANTHROPIC_API_KEY": "k"}
CATALOG = load_catalog(default_config_dir(), KEYS)
NOW = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
LIST_EVENTS = ToolSpec(
    "calendar__list_events",
    "List events on a day.",
    {
        "type": "object",
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
        "additionalProperties": False,
    },
)
SEARCH_MAIL = ToolSpec(
    "gmail__search_messages", "Search mail.", {"type": "object", "properties": {"q": {"type": "string"}}}
)


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.answer = ""

    async def emit(self, type_: str, data: dict[str, Any] | None = None) -> None:
        self.events.append((type_, data or {}))
        if type_ == "answer.reset":
            self.answer = ""

    async def text(self, delta: str, *, stream: str = "answer") -> None:
        self.answer += delta

    async def flush(self) -> None:
        pass

    def types(self) -> list[str]:
        return [t for t, _ in self.events]


def make_ctx(fake: ScriptedLLM, mode: str, provider: str, tools=None, limits: Limits | None = None):
    gateway = Gateway(CATALOG, CATALOG.mode(mode), env=KEYS, allow_paid=True, adapters={provider: fake})
    recorder = Recorder()
    ctx = RunContext(gateway, recorder, tools or NoTools(), limits or Limits(), NOW)
    return ctx, recorder


def toolbox(log: list[str] | None = None, delay: float = 0) -> StaticToolBox:
    async def list_events(args):
        if log is not None:
            log.append("calendar-start")
        await asyncio.sleep(delay)
        if log is not None:
            log.append("calendar-end")
        return '[{"title": "Standup", "start": "2026-12-11T09:00:00Z"}]'

    async def search(args):
        if log is not None:
            log.append("mail-start")
        await asyncio.sleep(delay)
        if log is not None:
            log.append("mail-end")
        return '[{"from": "dana@acme.com", "subject": "Contract"}]'

    return StaticToolBox({"calendar": [(LIST_EVENTS, list_events)], "mail": [(SEARCH_MAIL, search)]})


async def run(ctx, mode: str, text: str) -> str:
    return await run_graph(ctx, CATALOG.mode(mode).strategy, opening_messages(ctx, [], text))


# ----------------------------------------------------------------------------------- agentic


async def test_agentic_answers_directly_when_no_delegation_is_needed() -> None:
    fake = ScriptedLLM([Step(text="Hello! How can I help?")])
    ctx, rec = make_ctx(fake, "claude-balanced", "anthropic")
    assert await run(ctx, "claude-balanced", "hi") == "Hello! How can I help?"
    assert rec.answer == "Hello! How can I help?"
    # No integrations connected: only the Research agent (provider web search) is offered.
    assert [t.name for t in fake.requests[0].tools] == ["delegate_to_research"]
    assert "Today: Thursday 2026-12-10." in fake.requests[0].messages[-1].text


async def test_agentic_delegates_in_parallel_and_merges_reports() -> None:
    order: list[str] = []

    def orchestrator_first(req: ChatRequest) -> Step:
        names = {t.name for t in req.tools}
        assert names == {"delegate_to_calendar", "delegate_to_mail", "delegate_to_research"}
        assert all(t.input_schema["additionalProperties"] is False for t in req.tools)
        return Step(
            text="Checking your calendar and inbox.",
            tool_calls=[
                ("delegate_to_calendar", {"goal": "List events on 2026-12-11"}),
                ("delegate_to_mail", {"goal": "Find unread mail from Dana"}),
            ],
        )

    def specialist(agent_tool: str, args: dict) -> Any:
        def step(req: ChatRequest) -> Step:
            return Step(tool_calls=[(agent_tool, args)])

        return step

    def report(text: str) -> Any:
        return lambda req: Step(text=text)

    def orchestrator_final(req: ChatRequest) -> Step:
        results = req.messages[-1].tool_results
        assert len(results) == 2
        assert all("<specialist_report" in r.content for r in results)
        return Step(text="Tomorrow: Standup at 9. Dana emailed about the contract.")

    # Calls interleave across the two parallel specialists, so dispatch on the agent's prompt.
    def by_agent(req: ChatRequest) -> Step:
        if "Calendar agent" in req.system:
            return (
                specialist("calendar__list_events", {"day": "2026-12-11"})
                if not req.messages[-1].tool_results
                else report("Standup 09:00 UTC")
            )(req)
        return (
            specialist("gmail__search_messages", {"q": "from:dana"})
            if not req.messages[-1].tool_results
            else report("Dana: Contract")
        )(req)

    fake = ScriptedLLM([orchestrator_first, by_agent, by_agent, by_agent, by_agent, orchestrator_final])
    tools = toolbox(order, delay=0.05)
    ctx, rec = make_ctx(fake, "claude-balanced", "anthropic", tools)
    answer = await run(ctx, "claude-balanced", "What's tomorrow look like and did Dana email?")

    assert answer == "Tomorrow: Standup at 9. Dana emailed about the contract."
    assert rec.answer == answer  # the preamble was reset before the final answer
    assert ("answer.reset", {"note": "Checking your calendar and inbox."}) in rec.events
    # Both specialists started before either finished: they ran in parallel.
    assert order.index("mail-start") < order.index("calendar-end")
    assert order.index("calendar-start") < order.index("mail-end")
    assert rec.types().count("agent.started") == 2
    assert rec.types().count("agent.finished") == 2
    assert {c[1] for c in tools.calls} == {"calendar__list_events", "gmail__search_messages"}
    # Specialists use the specialist model; the orchestrator the orchestrator model.
    models = {(r.system.split(".")[0][:40], r.model) for r in fake.requests}
    assert any(m == "claude-haiku-5-5" for _, m in models)
    assert ctx.agents_used["orchestrator"]["model"] == "Claude Sonnet 5.5"
    assert ctx.agents_used["calendar"]["model"] == "Claude Haiku 5.5"


async def test_specialist_tool_errors_are_returned_to_the_model() -> None:
    async def broken(args):
        raise RuntimeError("calendar API down")

    tools = StaticToolBox({"calendar": [(LIST_EVENTS, broken)]})

    def specialist(req: ChatRequest) -> Step:
        results = req.messages[-1].tool_results
        if not results:
            return Step(tool_calls=[("calendar__list_events", {"day": "2026-12-11"})])
        assert results[0].is_error
        assert "calendar API down" in results[0].content
        return Step(text="The calendar is unavailable right now.")

    fake = ScriptedLLM(
        [
            Step(tool_calls=[("delegate_to_calendar", {"goal": "events tomorrow"})]),
            specialist,
            specialist,
            Step(text="I couldn't reach your calendar."),
        ]
    )
    ctx, _ = make_ctx(fake, "claude-balanced", "anthropic", tools)
    assert await run(ctx, "claude-balanced", "tomorrow?") == "I couldn't reach your calendar."


async def test_an_empty_specialist_reply_is_nudged_once() -> None:
    def after_nudge(req: ChatRequest) -> Step:
        assert [m.role for m in req.messages] == ["user", "user"]  # the empty turn was dropped
        assert "Your reply was empty" in req.messages[-1].text
        return Step(tool_calls=[("calendar__list_events", {"day": "2026-12-11"})])

    fake = ScriptedLLM(
        [
            Step(json={"clarify": "", "steps": [{"agent": "calendar", "goal": "events today"}]}),
            Step(text=""),
            after_nudge,
            Step(text="Standup 09:00"),
            Step(text="You have Standup at 9."),
        ]
    )
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "what's on today?") == "You have Standup at 9."
    assert any(k == "agent.tool" for k, _ in rec.events)


async def test_specialist_step_limit_is_enforced() -> None:
    loop_forever = lambda req: Step(tool_calls=[("calendar__list_events", {"day": "x"})])  # noqa: E731

    def report(req: ChatRequest) -> Step:
        assert req.tools == []  # the last call can only report
        assert "no steps left" in req.messages[-1].text
        assert req.messages[-1].tool_results[0].content == "Not run: the step limit was reached."
        return Step(text="Found Standup at 9; did not check Friday.")

    fake = ScriptedLLM(
        [Step(tool_calls=[("delegate_to_calendar", {"goal": "g"})])]
        + [loop_forever] * 3
        + [report, Step(text="done")]
    )
    ctx, rec = make_ctx(fake, "claude-balanced", "anthropic", toolbox(), Limits(specialist_steps=3))
    assert await run(ctx, "claude-balanced", "x") == "done"
    finished = next(d for t, d in rec.events if t == "agent.finished")
    assert finished["steps"] == 3
    assert finished["summary"] == "(Stopped at the step limit) Found Standup at 9; did not check Friday."


async def test_orchestrator_turn_limit_forces_a_final_answer() -> None:
    delegate = Step(tool_calls=[("delegate_to_calendar", {"goal": "g"})])
    fake = ScriptedLLM(
        [
            delegate,
            Step(text="r1"),
            delegate,
            Step(text="r2"),
            lambda req: Step(text=f"tools={len(req.tools)}"),
        ]
    )
    ctx, _ = make_ctx(fake, "claude-balanced", "anthropic", toolbox(), Limits(orchestrator_turns=3))
    assert await run(ctx, "claude-balanced", "x") == "tools=0"


async def test_delegations_per_turn_are_capped() -> None:
    calls = [("delegate_to_calendar", {"goal": f"g{i}"}) for i in range(6)]
    fake = ScriptedLLM([Step(tool_calls=calls)] + [Step(text="r")] * 2 + [Step(text="final")])
    ctx, rec = make_ctx(fake, "claude-balanced", "anthropic", toolbox(), Limits(delegations_per_turn=2))
    assert await run(ctx, "claude-balanced", "x") == "final"
    assert rec.types().count("agent.started") == 2


# ----------------------------------------------------------------------------------- scaffolded


async def test_scaffolded_without_integrations_skips_planning() -> None:
    fake = ScriptedLLM([Step(text="Hi there.")])
    ctx, _ = make_ctx(fake, "open-local", "ollama")
    assert await run(ctx, "open-local", "hello") == "Hi there."
    assert len(fake.requests) == 1
    assert fake.requests[0].model == "qwen3:4b-instruct"


async def test_scaffolded_plans_delegates_and_composes() -> None:
    def plan(req: ChatRequest) -> Step:
        name, schema = req.output_schema
        assert name == "Plan"
        assert schema["properties"]["steps"]["items"]["properties"]["agent"]["enum"] == ["mail", "calendar"]
        return Step(json={"clarify": "", "steps": [{"agent": "calendar", "goal": "events on 2026-12-11"}]})

    def compose(req: ChatRequest) -> Step:
        assert "Standup 09:00" in req.messages[-1].text
        return Step(text="You have Standup at 9.")

    fake = ScriptedLLM(
        [
            plan,
            Step(tool_calls=[("calendar__list_events", {"day": "2026-12-11"})]),
            Step(text="Standup 09:00"),
            compose,
        ]
    )
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "what's tomorrow?") == "You have Standup at 9."
    assert rec.answer == "You have Standup at 9."


async def test_scaffolded_steps_run_in_order_and_see_earlier_reports() -> None:
    plan = Step(
        json={
            "clarify": "",
            "steps": [
                {"agent": "calendar", "goal": "find free slots with Priya"},
                {"agent": "mail", "goal": "email Priya the slots"},
            ],
        }
    )

    def mail_step(req: ChatRequest) -> Step:
        task = req.messages[0].text
        assert "Goal: email Priya the slots" in task
        assert "Tue 09:00, Wed 09:00" in task  # the calendar step's report
        return Step(text="Proposed the email.")

    # (the mail step proposes nothing here, so it gets the one follow-through nudge)
    fake = ScriptedLLM(
        [plan, Step(text="Free: Tue 09:00, Wed 09:00"), mail_step, Step(text="Drafted."), Step(text="Done.")]
    )
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "find a time with Priya and email her") == "Done."
    started = [d["goal"] for k, d in rec.events if k == "agent.started"]
    assert started == ["find free slots with Priya", "email Priya the slots"]  # the timeline stays clean


async def test_the_final_answer_is_told_what_was_actually_prepared() -> None:
    plan = Step(json={"clarify": "", "steps": [{"agent": "calendar", "goal": "events today"}]})

    def compose(req: ChatRequest) -> Step:
        assert "no email, invitation or calendar change was prepared" in req.messages[-1].text
        return Step(text="Nothing was sent.")

    fake = ScriptedLLM([plan, Step(text="Standup 09:00"), compose])
    ctx, _ = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "email Dana") == "Nothing was sent."

    def compose_with_card(req: ChatRequest) -> Step:
        assert "waiting for the owner's approval in the card below, not done yet: Email to dana" in (
            req.messages[-1].text
        )
        return Step(text="Ready for you to approve.")

    fake = ScriptedLLM([plan, Step(text="Drafted"), compose_with_card])
    ctx, _ = make_ctx(fake, "open-local", "ollama", toolbox())
    ctx.proposals.append("Email to dana@acme.example: Running late")
    assert await run(ctx, "open-local", "email Dana") == "Ready for you to approve."

    # A reply that claims it was sent gets the plain reminder appended (and streamed).
    fake = ScriptedLLM([plan, Step(text="Drafted"), Step(text="I have emailed Dana.")])
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    ctx.proposals.append("Email to dana@acme.example: Running late")
    answer = await run(ctx, "open-local", "email Dana")
    assert answer.endswith("Nothing has been sent yet: it needs your approval in the card below.")
    assert rec.answer == answer

    # Nothing prepared, but the reply says there is a card: corrected the same way.
    fake = ScriptedLLM([plan, Step(text="Standup"), Step(text="It is ready to review in the card below.")])
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    answer = await run(ctx, "open-local", "email Dana")
    assert answer.endswith("no email or invitation was prepared this time, so there is nothing to approve.")
    assert rec.answer == answer


@pytest.mark.parametrize(
    ("answer", "claims"),
    [
        ("I've sent the email to Dana.", True),
        ("Your invitation has been booked.", True),
        ("The draft is ready to review in the card below.", True),
        ("Nothing was sent.", False),
        ("I haven't sent anything yet.", False),
        ("Dana sent you two emails about the contract.", False),
        ("You have Standup at 9.", False),
    ],
)
def test_claims_done(answer, claims) -> None:
    from meridian.agents.graph import claims_done

    assert claims_done(answer) is claims


async def test_the_mail_agent_is_asked_once_to_draft_the_email_it_was_given() -> None:
    from meridian.agents.loop import FOLLOW_THROUGH

    seen: list[str] = []

    def draft(req: ChatRequest) -> Step:
        seen.append(req.messages[-1].text)
        return Step(text="Drafted it.")

    fake = ScriptedLLM(
        [
            Step(
                json={
                    "clarify": "",
                    "steps": [{"agent": "mail", "goal": "Email sam@northwind.example the list"}],
                }
            ),
            Step(text="Recipient is Sam Patel. Ready to send."),
            draft,
            Step(text="Done."),
        ]
    )
    ctx, _ = make_ctx(fake, "open-local", "ollama", toolbox())
    await run(ctx, "open-local", "Email the list to sam@northwind.example")
    assert seen == [FOLLOW_THROUGH]


async def test_the_calendar_agent_is_asked_once_to_prepare_the_change_it_was_given() -> None:
    from meridian.agents.loop import CALENDAR_FOLLOW_THROUGH

    seen: list[str] = []

    def prepare(req: ChatRequest) -> Step:
        seen.append(req.messages[-1].text)
        return Step(text="Prepared it.")

    fake = ScriptedLLM(
        [
            Step(
                json={
                    "clarify": "",
                    "steps": [{"agent": "calendar", "goal": "Find a free hour Friday and book it"}],
                }
            ),
            Step(text="Friday 10:00 is free. It's ready in the card below."),
            prepare,
            Step(text="Done."),
        ]
    )
    ctx, _ = make_ctx(fake, "open-local", "ollama", toolbox())
    await run(ctx, "open-local", "Book an hour on Friday")
    assert seen == [CALENDAR_FOLLOW_THROUGH]


async def test_the_tasks_agent_is_asked_once_to_make_the_change_it_reported_as_done() -> None:
    from meridian.agents.loop import TASKS_FOLLOW_THROUGH

    seen: list[str] = []

    def act(req: ChatRequest) -> Step:
        seen.append(req.messages[-1].text)
        return Step(text="Created it.")

    fake = ScriptedLLM(
        [
            Step(
                json={
                    "clarify": "",
                    "steps": [{"agent": "tasks", "goal": "Create a task to renew the insurance"}],
                }
            ),
            Step(text="You have a new task: Renew insurance."),  # claims it without calling create_task
            act,
            Step(text="Done."),
        ]
    )
    list_tasks = ToolSpec("tasks__list_tasks", "List tasks.", {"type": "object", "properties": {}})

    async def no_tasks(args):
        return "[]"

    ctx, _ = make_ctx(fake, "open-local", "ollama", StaticToolBox({"tasks": [(list_tasks, no_tasks)]}))
    await run(ctx, "open-local", "Remind me to renew the insurance")
    assert seen == [TASKS_FOLLOW_THROUGH]


@pytest.mark.parametrize(
    ("goal", "nudged"),
    [
        ("Find a free hour on Friday and book it", True),
        ("Move the Acme call to Friday 11:00", True),
        ("Cancel lunch with Maya on Saturday", True),
        ("List the owner's events on 2026-12-10", False),
        ("Find three 30-minute free slots next week", False),
    ],
)
def test_calendar_goals_that_change_something_are_recognised(goal: str, nudged: bool) -> None:
    from meridian.agents.loop import CALENDAR_GOAL

    assert bool(CALENDAR_GOAL.search(goal)) is nudged


async def test_scaffolded_repairs_invalid_plan_json_once() -> None:
    fake = ScriptedLLM([Step(text="not json"), Step(json={"clarify": "", "steps": []}), Step(text="ok")])
    ctx, _ = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "x") == "ok"
    assert "not valid JSON" in fake.requests[1].messages[-1].text


async def test_scaffolded_drops_unknown_agents_and_asks_clarifying_questions() -> None:
    fake = ScriptedLLM(
        [Step(json={"clarify": "Which Dana do you mean?", "steps": [{"agent": "nope", "goal": "x"}]})]
    )
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    assert await run(ctx, "open-local", "email Dana") == "Which Dana do you mean?"
    assert rec.answer == "Which Dana do you mean?"


@pytest.mark.parametrize("mode", ["claude-balanced", "open-local"])
async def test_history_is_replayed_as_plain_text(mode: str) -> None:
    provider = "anthropic" if mode == "claude-balanced" else "ollama"
    fake = ScriptedLLM([Step(text="Sure.")])
    ctx, _ = make_ctx(fake, mode, provider)
    messages = opening_messages(ctx, [("user", "hi"), ("assistant", "hello")], "and now?")
    await run_graph(ctx, CATALOG.mode(mode).strategy, messages)
    sent = fake.requests[0].messages
    assert [(m.role, m.text) for m in sent[:2]] == [("user", "hi"), ("assistant", "hello")]


async def test_research_agent_uses_provider_web_search_in_paid_modes() -> None:
    def research(req: ChatRequest) -> Step:
        assert req.web_search is True
        return Step(text="Found 3 spaces [1][2][3].")

    fake = ScriptedLLM(
        [
            Step(tool_calls=[("delegate_to_research", {"goal": "co-working near Shoreditch"})]),
            research,
            Step(text="ok"),
        ]
    )
    ctx, _ = make_ctx(fake, "claude-balanced", "anthropic")
    assert await run(ctx, "claude-balanced", "find co-working") == "ok"


async def test_research_is_not_offered_when_the_model_has_no_web_search() -> None:
    fake = ScriptedLLM([Step(text="Hi")])
    ctx, _ = make_ctx(fake, "open-local", "ollama")
    from meridian.agents.graph import available_specialists

    assert await available_specialists(ctx) == []


def test_build_timeline_folds_agent_events_per_delegation() -> None:
    from meridian.agents.runner import build_timeline

    timeline = build_timeline(
        [
            ("agent.started", {"agent": "calendar", "goal": "tomorrow", "call_id": "a"}),
            ("agent.started", {"agent": "mail", "goal": "Dana", "call_id": "b"}),
            ("agent.tool", {"agent": "calendar", "tool": "calendar__list_events"}),
            ("agent.finished", {"agent": "mail", "call_id": "b", "ok": True, "summary": "1 email", "ms": 40}),
            (
                "agent.finished",
                {"agent": "calendar", "call_id": "a", "ok": False, "summary": "down", "ms": 90},
            ),
        ]
    )
    assert timeline == [
        {
            "agent": "calendar",
            "goal": "tomorrow",
            "tools": ["calendar__list_events"],
            "ok": False,
            "summary": "down",
            "ms": 90,
            "steps": None,
        },
        {
            "agent": "mail",
            "goal": "Dana",
            "tools": [],
            "ok": True,
            "summary": "1 email",
            "ms": 40,
            "steps": None,
        },
    ]


@pytest.mark.parametrize(
    ("agent", "goal", "routed"),
    [
        ("memory", "Compose a concise email to sam@northwind.example listing the spaces", "mail"),
        ("research", "Email sam@northwind.example the list", "mail"),
        ("memory", "Send Tom the clause", "mail"),
        ("memory", "Retrieve the email address for Sam", "memory"),  # a lookup, not an email
        ("memory", "Save the alias 'my landlord' with email tom@lettings.example", "memory"),
        ("calendar", "Find free slots", "calendar"),
    ],
)
def test_email_writing_steps_go_to_the_mail_agent(agent, goal, routed) -> None:
    from meridian.agents.graph import _route_mail_steps

    names = {"mail", "memory", "research", "calendar"}
    assert _route_mail_steps({"agent": agent, "goal": goal}, names)["agent"] == routed
    assert _route_mail_steps({"agent": agent, "goal": goal}, names - {"mail"})["agent"] == agent


def test_a_requested_email_is_never_dropped_from_the_plan() -> None:
    from meridian.agents.graph import _ensure_requested_email

    names = {"mail", "memory", "research"}
    request = "Find three co-working spaces in Bristol and email the list to sam@northwind.example."
    research = {"agent": "research", "goal": "Find three co-working spaces"}
    extra = [research, {"agent": "memory", "goal": "Save the list"}, {"agent": "research", "goal": "Verify"}]
    steps = _ensure_requested_email(extra, names, request, 3)
    assert [s["agent"] for s in steps] == ["research", "memory", "mail"]
    assert steps[-1]["goal"].startswith("Email sam@northwind.example as the owner asked")
    # Left alone: already has a mail step, no address, not asked to email, or nothing planned.
    with_mail = [research, {"agent": "mail", "goal": "Email Sam"}]
    assert _ensure_requested_email(with_mail, names, request, 3) == with_mail
    assert _ensure_requested_email([research], names, "email the list to Sam", 3) == [research]
    assert _ensure_requested_email([research], names, "is sam@northwind.example a client?", 3) == [research]
    assert _ensure_requested_email([], names, request, 3) == []


async def test_the_scaffolded_plan_gets_the_requested_email_step() -> None:
    fake = ScriptedLLM(
        [
            Step(json={"clarify": "", "steps": [{"agent": "calendar", "goal": "events today"}]}),
            Step(text="Standup 09:00"),
            Step(text="Emailed the agenda."),
            Step(text="Drafted."),  # reply to the follow-through nudge
            Step(text="Done."),
        ]
    )
    ctx, rec = make_ctx(fake, "open-local", "ollama", toolbox())
    await run(ctx, "open-local", "Email today's events to sam@northwind.example")
    started = [d["agent"] for t, d in rec.events if t == "agent.started"]
    assert started == ["calendar", "mail"]
