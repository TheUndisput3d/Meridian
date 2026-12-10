"""The supervisor graph, in two strategies sharing the same specialists, tools and events.

Agentic (frontier / large models)::

    START -> orchestrator --(delegate_to_* calls)--> Send(specialist) x N --> collect --> orchestrator
                          \\--(no calls)--> END

Scaffolded (small local models)::

    START -> plan --(steps)--> Send(specialist) x N --> compose --> END
                  \\--(no steps)-----------------------/

Independent delegations run in parallel (LangGraph ``Send``). Turn counts, delegation counts and
specialist steps are capped in code.
"""

from __future__ import annotations

import json
import operator
import re
from dataclasses import replace
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send

from meridian.agents.clock import date_guide
from meridian.agents.context import RunContext
from meridian.agents.loop import MAIL_GOAL, run_specialist
from meridian.agents.specs import SPECIALISTS, AgentSpec, prompt
from meridian.llm.types import ChatRequest, LLMError, Message, ToolCall, ToolResult, ToolSpec
from meridian.observability.tracing import preview, traced

DELEGATE_PREFIX = "delegate_to_"


class Delegation(TypedDict):
    call_id: str
    agent: str
    goal: str


class Report(TypedDict):
    call_id: str
    agent: str
    text: str
    ok: bool


def _reports(left: list[Report], right: list[Report] | None) -> list[Report]:
    """Reducer: append reports; ``None`` clears them (after they are folded into the history)."""
    return [] if right is None else left + right


class State(TypedDict, total=False):
    messages: Annotated[list[Message], operator.add]
    pending: list[Delegation]
    reports: Annotated[list[Report], _reports]
    turns: int
    final: str
    clarify: str


async def available_specialists(ctx: RunContext) -> list[AgentSpec]:
    web = ctx.gateway.model_for("specialist").capabilities.web_search
    out = []
    for spec in SPECIALISTS.values():
        tools = await ctx.tools.tools_for(spec.name)
        if not tools and not (spec.native_web_search and web):
            continue
        if spec.name == "integrations":
            # The planner can't know what the owner connected: list the tools it would get.
            names = ", ".join(t.name for t in tools[:15])
            spec = replace(spec, description=f"{spec.description} Its tools: {names}.")
        out.append(spec)
    return out


def delegate_tool(spec: AgentSpec) -> ToolSpec:
    return ToolSpec(
        name=f"{DELEGATE_PREFIX}{spec.name}",
        description=f"Ask the {spec.title}. {spec.description}",
        input_schema={
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": "A self-contained goal with names and absolute dates; "
                    "the specialist cannot see this conversation.",
                }
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
    )


def report_block(report: Report) -> str:
    status = "" if report["ok"] else ' status="incomplete"'
    return f'<specialist_report agent="{report["agent"]}"{status}>\n{report["text"]}\n</specialist_report>'


def time_note(ctx: RunContext) -> str:
    note = f"[Date and time]\n{date_guide(ctx.now, ctx.timezone)}\n[End]"
    if ctx.owner_note:
        note += f"\n[What you know about the owner]\n{ctx.owner_note}\n[End]"
    return note


def actions_note(ctx: RunContext) -> str:
    """What was actually prepared this turn, from code, so the answer can't claim more than happened."""
    if not ctx.proposals:
        return (
            "[Facts for your reply: no email, invitation or calendar change was prepared or sent this "
            "turn. Do not say anything was sent, booked or drafted.]"
        )
    titles = "; ".join(ctx.proposals)
    return (
        f"[Facts for your reply: waiting for the owner's approval in the card below, not done yet: {titles}. "
        "Nothing else was prepared or sent.]"
    )


APPROVAL_WORDS = re.compile(r"approv|confirm|review|card", re.IGNORECASE)
# An answer that says something was prepared or done (checked only when nothing was).
DONE_CLAIM = re.compile(
    r"\bcards?\b|ready to (send|review|approve)|\b(i('ve| have)?|has been|have been|was|were) "
    r"(sent|drafted|prepared|booked|scheduled|emailed)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(no|not|nothing|never|nor)\b|n't\b", re.IGNORECASE)


def claims_done(answer: str) -> bool:
    """True if some sentence says something was prepared, sent or booked (and doesn't negate it)."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", answer)
    return any(DONE_CLAIM.search(s) and not NEGATION.search(s) for s in sentences)


async def with_approval_reminder(ctx: RunContext, answer: str) -> str:
    """Small models sometimes write "I've sent it" despite the facts line. If something is waiting
    for approval and the answer never says so, add one plain sentence (streamed like the rest)."""
    if not ctx.proposals:
        if not claims_done(answer):
            return answer
        line = (
            "\n\nTo be clear: no email or invitation was prepared this time, so there is nothing to approve."
        )
    elif APPROVAL_WORDS.search(answer):
        return answer
    else:
        count = len(ctx.proposals)
        line = (
            f"\n\nNothing has been sent yet: {'it needs' if count == 1 else 'they need'} your approval "
            f"in the card{'s' if count > 1 else ''} below."
        )
    await ctx.recorder.text(line)
    await ctx.recorder.flush()
    return answer + line


# --------------------------------------------------------------------------- shared specialist node


async def specialist_node(
    task: Delegation, runtime: Runtime[RunContext], *, background: str = ""
) -> dict[str, Any]:
    ctx = runtime.context
    spec = SPECIALISTS.get(task["agent"])
    if spec is None:
        text, ok = f"There is no {task['agent']} agent.", False
    else:
        try:
            result = await run_specialist(
                ctx, spec, task["goal"], call_id=task["call_id"], background=background
            )
            text, ok = result.text, result.ok
        except LLMError as error:
            await ctx.recorder.emit(
                "agent.finished",
                {"agent": spec.name, "call_id": task["call_id"], "ok": False, "summary": str(error)},
            )
            text, ok = f"The {spec.title} failed: {error}", False
    return {"reports": [Report(call_id=task["call_id"], agent=task["agent"], text=text, ok=ok)]}


def fan_out(state: State) -> list[Send] | str:
    pending = state.get("pending") or []
    if state.get("final") is not None or not pending:
        return END
    return [Send("specialist", d) for d in pending]


# --------------------------------------------------------------------------- agentic strategy


async def orchestrator_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    turns = state.get("turns", 0) + 1
    specialists = await available_specialists(ctx)
    last_turn = turns >= ctx.limits.orchestrator_turns
    tools = [] if last_turn else [delegate_tool(s) for s in specialists]
    response = await ctx.call_model(
        "orchestrator",
        "orchestrator",
        ChatRequest(
            model="",
            system=prompt("orchestrator"),
            messages=state["messages"],
            tools=tools,
            max_tokens=ctx.limits.orchestrator_max_tokens,
        ),
        stream_to="answer",
    )
    if response.stop_reason == "refusal":
        return {"messages": [response.message], "final": "I can't help with that request.", "turns": turns}
    calls = response.tool_calls[: ctx.limits.delegations_per_turn]
    if not calls:
        final = await with_approval_reminder(ctx, response.text)
        return {"messages": [response.message], "final": final, "turns": turns, "pending": []}

    if response.text.strip():
        # The streamed text was a preamble to delegating, not the answer.
        await ctx.recorder.emit("answer.reset", {"note": response.text.strip()})
    pending: list[Delegation] = []
    for call in calls:
        agent = call.name.removeprefix(DELEGATE_PREFIX)
        pending.append(Delegation(call_id=call.id, agent=agent, goal=str(call.arguments.get("goal", ""))))
    # Any calls beyond the cap still need a result so the history stays valid.
    message = response.message
    if len(response.tool_calls) > len(calls):
        message = Message(role="assistant", text=response.text, tool_calls=calls, native={})
    return {"messages": [message], "pending": pending, "turns": turns}


async def collect_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    by_id = {r["call_id"]: r for r in state.get("reports", [])}
    results = []
    for delegation in state.get("pending", []):
        report = by_id.get(delegation["call_id"])
        content = report_block(report) if report else "No report was returned."
        results.append(ToolResult(delegation["call_id"], content, is_error=not (report and report["ok"])))
    if results:
        last = results[-1]
        results[-1] = ToolResult(
            last.call_id, f"{last.content}\n\n{actions_note(runtime.context)}", last.is_error
        )
    return {"messages": [Message(role="user", tool_results=results)], "reports": None, "pending": []}


def build_agentic_graph() -> Any:
    graph = StateGraph(State, context_schema=RunContext)
    graph.add_node("orchestrator", orchestrator_node)
    # The specialist node receives a Send payload (Delegation), which add_node's overloads do not type.
    graph.add_node("specialist", specialist_node, input_schema=Delegation)  # type: ignore[call-overload]
    graph.add_node("collect", collect_node)
    graph.add_edge(START, "orchestrator")
    graph.add_conditional_edges("orchestrator", fan_out, ["specialist", END])
    graph.add_edge("specialist", "collect")
    graph.add_edge("collect", "orchestrator")
    return graph.compile()


# --------------------------------------------------------------------------- scaffolded strategy

PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "clarify": {"type": "string", "description": "A clarifying question, or empty."},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"agent": {"type": "string"}, "goal": {"type": "string"}},
                "required": ["agent", "goal"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["clarify", "steps"],
    "additionalProperties": False,
}


async def plan_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    specialists = await available_specialists(ctx)
    if not specialists:
        return {"pending": []}  # nothing to delegate to: go straight to the composer
    listing = "\n".join(f"- {s.name}: {s.description}" for s in specialists)
    schema = json.loads(json.dumps(PLAN_SCHEMA))
    schema["properties"]["steps"]["items"]["properties"]["agent"]["enum"] = [s.name for s in specialists]
    messages = list(state["messages"])
    plan: dict[str, Any] | None = None
    for _attempt in range(2):  # one repair retry for malformed JSON
        response = await ctx.call_model(
            "orchestrator",
            "orchestrator",
            ChatRequest(
                model="",
                system=prompt("planner").replace("{specialists}", listing),
                messages=messages,
                output_schema=("Plan", schema),
                max_tokens=1024,
            ),
        )
        try:
            plan = json.loads(response.text)
            break
        except json.JSONDecodeError:
            messages = [
                *messages,
                response.message,
                Message.user("That was not valid JSON. Reply with JSON only."),
            ]
    if plan is None:
        await ctx.recorder.emit(
            "agent.note", {"agent": "orchestrator", "text": "Planner failed; answering directly."}
        )
        return {"pending": []}
    names = {s.name for s in specialists}
    steps = [s for s in plan.get("steps", []) if s.get("agent") in names][: ctx.limits.delegations_per_turn]
    steps = [_route_mail_steps(s, names) for s in steps]
    steps = _ensure_requested_email(steps, names, ctx.request, ctx.limits.delegations_per_turn)
    if plan.get("clarify") and not steps:
        return {"pending": [], "clarify": plan["clarify"]}
    pending = [Delegation(call_id=f"step_{i}", agent=s["agent"], goal=s["goal"]) for i, s in enumerate(steps)]
    return {"pending": pending}


# A goal that starts by writing or sending email is mail work, whichever agent the planner picked
# (small models sometimes give it to the memory or research agent, which cannot send anything).


def _route_mail_steps(step: dict[str, Any], names: set[str]) -> dict[str, Any]:
    if step["agent"] != "mail" and "mail" in names and MAIL_GOAL.match(step.get("goal", "")):
        return {**step, "agent": "mail"}
    return step


EMAIL_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
ASKS_TO_EMAIL = re.compile(r"\b(e-?mail|send|reply|forward)\b", re.I)


def _ensure_requested_email(
    steps: list[dict[str, Any]], names: set[str], request: str, limit: int
) -> list[dict[str, Any]]:
    """If the owner asked to email a written-out address and the plan has no mail step, add one.

    Small planners sometimes drop the last part of a request; the owner then gets an answer and no
    draft. The added step only prepares a proposal: nothing is sent without the owner's approval.
    """
    addresses = list(dict.fromkeys(m.group(0) for m in EMAIL_ADDRESS.finditer(request)))
    if not steps or not addresses or "mail" not in names or not ASKS_TO_EMAIL.search(request):
        return steps
    if any(s["agent"] == "mail" for s in steps):
        return steps
    goal = (
        f"Email {', '.join(addresses)} as the owner asked, using the results of the steps before: {request}"
    )
    return [*steps[: limit - 1], {"agent": "mail", "goal": goal}]


async def compose_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    if state.get("clarify"):
        await ctx.recorder.text(state["clarify"])
        await ctx.recorder.flush()
        return {"final": state["clarify"]}
    reports = state.get("reports", [])
    messages = list(state["messages"])
    if reports:
        blocks = "\n\n".join(report_block(r) for r in reports)
        messages.append(
            Message.user(
                f"Specialist reports:\n\n{blocks}\n\n{actions_note(ctx)}\n\nNow write the reply to the owner."
            )
        )
    response = await ctx.call_model(
        "orchestrator",
        "orchestrator",
        ChatRequest(
            model="",
            system=prompt("composer"),
            messages=messages,
            max_tokens=ctx.limits.orchestrator_max_tokens,
        ),
        stream_to="answer",
    )
    return {"final": await with_approval_reminder(ctx, response.text)}


async def steps_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    """Run the plan's steps in order; each one sees the earlier steps' reports.

    Small local models get one model call at a time anyway, and later steps often need earlier
    results (find free times, then email them), so order beats parallelism here.
    """
    reports: list[Report] = []
    for task in state.get("pending") or []:
        background = "\n\n".join(report_block(r) for r in reports)
        out = await specialist_node(task, runtime, background=background)
        reports.extend(out["reports"])
    return {"reports": reports, "pending": []}


def route_plan(state: State) -> str:
    return "steps" if state.get("pending") else "compose"


def build_scaffolded_graph() -> Any:
    graph = StateGraph(State, context_schema=RunContext)
    graph.add_node("plan", plan_node)
    graph.add_node("steps", steps_node)
    graph.add_node("compose", compose_node)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", route_plan, ["steps", "compose"])
    graph.add_edge("steps", "compose")
    graph.add_edge("compose", END)
    return graph.compile()


_GRAPHS: dict[str, Any] = {}


def graph_for(strategy: str) -> Any:
    if strategy not in _GRAPHS:
        _GRAPHS[strategy] = build_agentic_graph() if strategy == "agentic" else build_scaffolded_graph()
    return _GRAPHS[strategy]


def opening_messages(ctx: RunContext, history: list[tuple[str, str]], user_text: str) -> list[Message]:
    """Prior turns as plain text (they may come from another mode/provider), then the new message."""
    messages = [
        Message(role="user" if role == "user" else "assistant", text=text) for role, text in history if text
    ]
    messages.append(Message.user(f"{time_note(ctx)}\n\n{user_text}"))
    ctx.request = user_text
    return messages


async def run_graph(ctx: RunContext, strategy: str, messages: list[Message]) -> str:
    attributes = {"meridian.mode": ctx.gateway.mode.id, "meridian.strategy": strategy}
    with traced("turn", "CHAIN", **attributes) as span:
        result = await graph_for(strategy).ainvoke({"messages": messages, "turns": 0}, context=ctx)
        final = str(result.get("final") or "")
        if (out := preview(final)) is not None:
            span.set_attribute("output.value", out)
        return final


__all__ = ["ToolCall", "build_agentic_graph", "build_scaffolded_graph", "opening_messages", "run_graph"]
