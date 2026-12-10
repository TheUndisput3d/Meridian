"""The agent runtime: one conversation, several agents, no relay.

Every agent that works on a turn reads the same transcript (``agents/transcript.py``): the owner's
own words, everything the agents did and what came of it. The agent that understands the request is
the one that acts on it and the one that answers. Nothing is summarised from one model call to the
next, so nothing is lost or made up on the way.

    START -> agent --(tool calls)--> tools --> agent
                   \\--(plain reply)--> END

Each turn starts at the router, which only chooses who gets the message. Passing a message on
names who works on it, never what they should do: each agent reads the transcript for itself.

- The router's tools are the agents themselves (``mail_agent``, ``tasks_agent``, and
  ``conversation_agent`` for talk that needs no account). It cannot write to the owner, so it cannot
  answer in place of acting.
- When a specialist has finished its part, the router gets the message back with the record of
  what was done, and either calls the agent for a piece that is still open or ends the turn
  (``nothing_left``). The router is the one that sees the whole message: a specialist asked to
  "reply yes and remind me on Friday" wrote the reminder into the email, while the router, on the
  same message, had already noted that the reminder was a task.
- A specialist that needs another agent's tools can also call that agent itself.
- Agents work one after the other. Each sees what the ones before did and wrote, and the agent
  that works last writes the reply, from the record of what was actually done.

Caps on model calls and on changes of agent per turn are enforced in code.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import replace
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from meridian.agents import window
from meridian.agents.clock import date_guide
from meridian.agents.context import RunContext
from meridian.agents.specs import DESK, FRONT, ROUTER, SPECIALISTS, AgentSpec, prompt
from meridian.agents.tools import WaitingCard
from meridian.agents.transcript import Entry, Turn, assistant_entry, cards, tools_entry, turns
from meridian.llm.actions import AWAITING
from meridian.llm.types import ChatRequest, Message, Role, ToolCall, ToolResult, ToolSpec
from meridian.observability.tracing import preview, traced

AGENT_TOOL = window.AGENT_TOOL
NOTHING_LEFT = window.NOTHING_LEFT
CONVERSATION = f"conversation{AGENT_TOOL}"
SEARCH = "search_conversation"
# Tokens left unassigned in every request, for what the estimate can't see (chat template, roles).
MARGIN_TOKENS = 200
# Share of the room for finished turns that is kept free for the work of the turn being answered.
CURRENT_TURN_SHARE = 0.4
SUMMARY_WORDS = 220
# An identical tool call (same tool, same arguments) that has failed this often is not run again.
REPEAT_FAILURES = 2


class State(TypedDict, total=False):
    active: str  # the agent working now
    parts: list[str]  # what each agent wrote when it finished; the last one is the reply
    shown: str  # the text the owner currently sees streamed as the answer
    stint: list[Message]  # its own replies and tool results since it took over
    stint_from: int  # how many work entries the turn already had when it took over
    pending: list[ToolCall]
    calls: int  # model calls so far this turn
    hand_overs: int  # changes from one working agent to the next so far (capped)
    hops: int  # every change of agent, for the timeline's ids
    used_chars: int  # size of the last request, to know the room left for tool results
    nudged: bool  # the one retry after an empty reply was used
    failures: dict[str, int]  # how often each exact tool call has failed this turn
    must_act: bool  # a specialist that has not used a tool yet: its step is a tool call, not a reply
    absent: list[str]  # agents the message needs and that cannot be used; the active agent says so
    started: float  # when the active agent took over (for the timeline)
    steps: int  # its model calls
    final: str


def role_of(agent: str) -> Role:
    return "orchestrator" if agent in DESK else "specialist"


def spec_of(agent: str) -> AgentSpec:
    return {ROUTER.name: ROUTER, FRONT.name: FRONT}.get(agent) or SPECIALISTS[agent]


def installed(ctx: RunContext) -> list[AgentSpec]:
    """The specialists this installation has."""
    return [s for s in SPECIALISTS.values() if ctx.agents is None or s.name in ctx.agents]


def has_own_tools(spec: AgentSpec, tools: list[ToolSpec]) -> bool:
    """An agent without the tools of its own server is not that agent: the mail agent left with only
    the contacts tools can neither read nor send mail, and would be offered as if it could."""
    if not spec.servers:
        return bool(tools)
    return any(t.name.startswith(f"{spec.servers[0]}__") for t in tools)


async def available_agents(ctx: RunContext) -> list[AgentSpec]:
    """Specialists that can do their work right now (have their own tools, or the provider's own web
    search)."""
    web = ctx.gateway.model_for("specialist").capabilities.web_search
    out = []
    for spec in installed(ctx):
        tools = await ctx.tools.tools_for(spec.name)
        if not has_own_tools(spec, tools) and not (spec.native_web_search and web):
            continue
        if spec.name == "integrations":
            # Nobody can know what the owner connected: list the tools it would get.
            names = ", ".join(t.name for t in tools[:15])
            spec = replace(spec, description=f"{spec.description} Its tools: {names}.")
        out.append(spec)
    return out


async def unavailable_agents(ctx: RunContext) -> list[AgentSpec]:
    """Specialists Meridian has but cannot use right now: the account is not connected, or its tool
    server cannot be reached. The integrations agent is left out: having nothing connected there is
    the normal state, not something missing."""
    there = {spec.name for spec in await available_agents(ctx)}
    return [s for s in installed(ctx) if s.name not in there and s.name != "integrations"]


async def waiting_cards(ctx: RunContext) -> list[WaitingCard] | None:
    """The cards waiting for approval right now, or None in a conversation that never had a card
    (nothing to say about them then)."""
    waiting = await ctx.tools.waiting()
    if waiting or cards(ctx.transcript.entries()):
        return waiting
    return None


async def roster(ctx: RunContext) -> list[AgentSpec]:
    """Every specialist that can be named, in a fixed order: those that can work now and those that
    cannot. The second kind is offered too. Left out, a message that needs the mail agent goes to
    whichever agent is nearest: with Google unreachable, "send this poem to Maya" went to the memory
    agent, which saved her address and answered that the poem was sent. Offered, it is chosen, and
    the owner is told what cannot be done (see ``tools_node``)."""
    known = {s.name: s for s in [*await available_agents(ctx), *await unavailable_agents(ctx)]}
    return [known[name] for name in SPECIALISTS if name in known]


def agent_tools(
    agents: list[AgentSpec],
    active: str,
    *,
    review: bool = False,
    worked: frozenset[str] = frozenset(),
    finished: frozenset[str] = frozenset(),
) -> list[ToolSpec]:
    """One tool per agent: calling it gives that agent the message.

    The router chooses among all of them (and the conversation agent); a working agent has the
    others for a piece of the message that is not its own. The tool is named after the agent
    because a small model picks the tool whose name matches what it wants to do next ("update the
    task list" leads to ``tasks_agent``). The tools take no arguments: the next agent reads the
    conversation, not a description of it.

    ``review``: the router has the message back after agents worked on it, and can also end the turn.
    ``worked``: the agents that already had this message once. The router can give it back to one
    of them, and the tool says what for: a piece of its work that no call in the record has done.
    ``finished``: the agents that are not offered again (see ``finished_on_turn``), or a small
    router sends the message back and forth between two agents that have nothing left to do.
    """
    nothing = {"type": "object", "properties": {}, "additionalProperties": False}
    tools: list[ToolSpec] = []
    lead, tail = "Give this message to", ""
    if active != ROUTER.name:
        lead, tail = "Pass this message to", " Use it for a piece of the message that needs its tools."
    elif not review:
        tools.append(
            ToolSpec(
                name=CONVERSATION,
                description=f"Give this message to Meridian's {FRONT.title}. {FRONT.description}",
                input_schema=nothing,
            )
        )
    for agent in agents:
        if agent.name == active or agent.name in finished:
            continue
        description = f"{lead} Meridian's {agent.title.lower()}. {agent.description}{tail}"
        if agent.name in worked:
            description = (
                f"Give this message back to Meridian's {agent.title.lower()}, which already worked on "
                "it. Only when a piece of the message is this agent's work and the record shows no "
                f"call that did it. {agent.description}"
            )
        tools.append(
            ToolSpec(name=f"{agent.name}{AGENT_TOOL}", description=description, input_schema=nothing)
        )
    if active == ROUTER.name and review:
        tools.append(
            ToolSpec(
                name=NOTHING_LEFT,
                description=(
                    "No agent is needed any more: every piece of the owner's message has been done, or "
                    "an agent asked the owner something that has to be answered first. The owner gets "
                    "what the last agent wrote."
                ),
                input_schema=nothing,
            )
        )
    return tools


def named_in(call: ToolCall) -> str:
    """The agent a call passes the message to."""
    return FRONT.name if call.name == CONVERSATION else call.name.removesuffix(AGENT_TOOL)


SEARCH_TOOL = ToolSpec(
    name=SEARCH,
    description=(
        "Search the whole conversation with the owner, including the early part you only see as a "
        "summary. Use it when you need an exact detail from far back (a name, an address, wording)."
    ),
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "A few words to look for."}},
        "required": ["query"],
        "additionalProperties": False,
    },
)


# How often one agent can be given the same message. The second time is for an agent that wrote a
# piece was done when its calls changed nothing: asked for a reply and a reminder, the tasks agent
# listed the tasks and wrote that it had created one.
GOES = 2


def goes_on_turn(ctx: RunContext) -> Counter[str]:
    """How often each specialist has been given the message being answered."""
    _, current = split_turns(ctx)
    goes: Counter[str] = Counter()
    previous = ""
    for entry in current.work:
        if entry.kind != "assistant":
            continue
        if entry.agent not in DESK and entry.agent != previous:
            goes[entry.agent] += 1
        previous = entry.agent
    return goes


def worked_on_turn(ctx: RunContext) -> frozenset[str]:
    """The specialists that have already worked on the message being answered."""
    return frozenset(goes_on_turn(ctx))


def acted_on_turn(ctx: RunContext) -> frozenset[str]:
    """The specialists whose work on this message created a card or changed something."""
    _, current = split_turns(ctx)
    return frozenset(
        entry.agent
        for entry in current.work
        if entry.kind == "tools"
        for result in entry.data.get("results", [])
        if result.get("card") or result.get("changed")
    )


def finished_on_turn(ctx: RunContext) -> frozenset[str]:
    """The specialists that cannot be given the message again, by the router or by another agent:
    they had it twice, or their work already created a card or changed something. Given a message
    back after it had made its card, an agent made the card a second time (once from the router,
    once from the calendar agent, which passed "email her the options" on to the mail agent after
    the email was already a card)."""
    twice = {agent for agent, goes in goes_on_turn(ctx).items() if goes >= GOES}
    return frozenset(twice | (acted_on_turn(ctx) & worked_on_turn(ctx)))


async def tools_for(ctx: RunContext, active: str, *, review: bool = False) -> list[ToolSpec]:
    # The two agents that decide who gets a message can name every agent. A working agent passes a
    # piece on only to agents that can take it: offered one that cannot, the mail agent called the
    # memory agent for "who introduced me to Chris?" instead of searching the mail.
    # (A version without the other agents in a specialist's tools was tried: the specialist then
    # had nowhere to go with a piece that was not its own, and wrote "I cannot send emails" or
    # "I've booked it" in place of passing it on.)
    agents = await roster(ctx) if active in DESK else await available_agents(ctx)
    if active == ROUTER.name:
        if not review:
            return agent_tools(agents, active)
        return agent_tools(
            agents, active, review=True, worked=worked_on_turn(ctx), finished=finished_on_turn(ctx)
        )
    tools = [] if active == FRONT.name else list(await ctx.tools.tools_for(active))
    # An agent whose work on this message is finished is not offered to anyone, router or agent.
    tools.extend(agent_tools(agents, active, finished=finished_on_turn(ctx)))
    if ctx.transcript.summary_upto:
        tools.append(SEARCH_TOOL)
    return tools


def system_for(ctx: RunContext, spec: AgentSpec) -> str:
    owner = ctx.owner_note.strip() or "(nothing saved yet)"
    if spec.name in DESK:
        return prompt(spec.name).format(owner=owner)
    return prompt("agent").format(
        title=spec.title, description=spec.description, guide=spec.guide, owner=owner
    )


def effective_window(ctx: RunContext, agent: str) -> int:
    """Tokens this agent's model may be sent in total (its window, capped for very large ones)."""
    return min(ctx.gateway.model_for(role_of(agent)).context_window, ctx.limits.view_tokens)


def prompt_room(ctx: RunContext, agent: str, system: str, tools: list[ToolSpec]) -> int:
    """Characters available for messages, after the reply, the system prompt and the tools."""
    fixed = (
        ctx.gauge.tokens(len(system) + window.tools_chars(tools)) + ctx.limits.reply_tokens + MARGIN_TOKENS
    )
    return max(ctx.gauge.chars(effective_window(ctx, agent) - fixed), 1000)


def reviewing(state: State) -> bool:
    """The router has the message back: agents have worked on it, and it decides what is left."""
    return state.get("active") == ROUTER.name and state.get("hops", 0) > 0


def split_turns(ctx: RunContext) -> tuple[list[Turn], Turn]:
    """(finished turns, the turn being answered)."""
    all_turns = turns(ctx.transcript.entries())
    if not all_turns:
        return [], Turn(run=ctx.run)
    return all_turns[:-1], all_turns[-1]


def build_view(
    ctx: RunContext, state: State, room_chars: int, waiting: list[WaitingCard] | None = None
) -> list[Message]:
    """The messages the active agent sees, fitted to ``room_chars``."""
    zone = window.zone_of(ctx.timezone)
    past, current = split_turns(ctx)
    earlier = current.work[: state.get("stint_from", 0)]
    worked = {e.agent for e in earlier if e.agent not in DESK}
    head = window.current_message(
        current,
        zone,
        date_note=date_guide(ctx.now, ctx.timezone),
        earlier_work=earlier,
        joined=bool(worked),
        again=state["active"] in worked,
        review=reviewing(state),
        unavailable=[(SPECIALISTS[n].title, SPECIALISTS[n].description) for n in state.get("absent") or []],
        waiting=waiting,
    )
    stint = list(state.get("stint") or [])
    settled = [window.settled_messages(turn, zone) for turn in past]

    def assemble() -> list[Message]:
        flat = [m for pair in settled for m in pair]
        return window.with_summary([*flat, head, *stint], ctx.transcript.summary)

    def size() -> int:
        return sum(window.message_chars(m) for m in assemble())

    if size() > room_chars:
        stint = window.shrink_stint(stint, size() - room_chars)
    # Last resort inside a turn (the roll at the start of the turn normally prevents it): leave out
    # the oldest finished turns for this call. They stay in the transcript and can be searched.
    while settled and size() > room_chars:
        settled.pop(0)
    return assemble()


# --------------------------------------------------------------------------- rolling old turns off


async def roll_if_needed(ctx: RunContext) -> None:
    """Before the turn starts: if the finished turns no longer fit, fold the oldest into the summary."""
    agents = [ROUTER, FRONT, *await available_agents(ctx)]
    rooms = []
    for spec in agents:
        tools = await tools_for(ctx, spec.name)
        rooms.append(prompt_room(ctx, spec.name, system_for(ctx, spec), tools))
    room = int(min(rooms) * (1 - CURRENT_TURN_SHARE))
    zone = window.zone_of(ctx.timezone)
    past, _ = split_turns(ctx)
    summary_chars = len(ctx.transcript.summary)
    count = window.roll_point([window.turn_chars(t, zone) for t in past], room - summary_chars)
    if count <= 0:
        return
    rolled = past[:count]
    await ctx.recorder.emit(
        "agent.note", {"agent": "meridian", "text": "Condensing the earlier part of this long conversation."}
    )
    text = "\n\n".join(
        f"{'Owner' if m.role == 'user' else 'Meridian'}: {m.text}"
        for turn in rolled
        for m in window.settled_messages(turn, zone)
    )
    budget = prompt_room(ctx, FRONT.name, prompt("summary"), []) - len(ctx.transcript.summary) - 400
    task = (
        f"Summary so far:\n{ctx.transcript.summary or '(none yet)'}\n\n"
        f"The next part of the conversation, to fold in:\n{text[: max(budget, 2000)]}\n\n"
        f"Write the updated summary (at most {SUMMARY_WORDS} words)."
    )
    response = await ctx.call_model(
        "meridian",
        "orchestrator",
        ChatRequest(model="", system=prompt("summary"), messages=[Message.user(task)], max_tokens=600),
    )
    summary = response.text.strip() or ctx.transcript.summary
    await ctx.transcript.set_summary(summary, rolled[-1].last_id)


# --------------------------------------------------------------------------- nodes


async def agent_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    active = state["active"]
    spec = spec_of(active)
    review = reviewing(state)
    calls = state.get("calls", 0) + 1
    out_of_calls = calls >= ctx.limits.turn_calls
    system = system_for(ctx, spec)
    tools = [] if out_of_calls else await tools_for(ctx, active, review=review)
    stint = list(state.get("stint") or [])
    parts = list(state.get("parts") or [])
    if out_of_calls and review:
        # No step left to give another agent: the turn ends with what the last one wrote.
        return {"calls": calls, **await _close(ctx, state, parts)}
    if out_of_calls:
        stint.append(
            Message.user(
                "[From the Meridian app: this was your last step for this message. Reply to the owner "
                "now. Say what is done and what is not.]"
            )
        )
    view = build_view(
        ctx, {**state, "stint": stint}, prompt_room(ctx, active, system, tools), await waiting_cards(ctx)
    )
    capabilities = ctx.gateway.model_for(role_of(active)).capabilities
    request = ChatRequest(
        model="",
        system=system,
        messages=view,
        tools=tools,
        max_tokens=ctx.limits.reply_tokens,
        web_search=spec.native_web_search and capabilities.web_search and not out_of_calls,
        # The router only chooses. (A model with its own tool calling can still answer in plain
        # text; on the first step of a turn that text is then the reply.) A specialist starts with
        # a tool: see ``_take_over``.
        tool_required=(active == ROUTER.name or bool(state.get("must_act"))) and bool(tools),
    )
    with traced(f"agent {active}", "AGENT", **{"meridian.agent": active}) as span:
        # While it reviews, the router writes nothing for the owner.
        response = await ctx.call_model(
            active, role_of(active), request, stream_to=None if review else "answer"
        )
        if (out := preview(response.text)) is not None:
            span.set_attribute("output.value", out)
    update: dict[str, Any] = {
        "calls": calls,
        "steps": state.get("steps", 0) + 1,
        "used_chars": window.request_chars(system, view, tools),
    }
    if response.stop_reason == "refusal":
        final = "I can't help with that request."
        await ctx.transcript.add(assistant_entry(active, final, []))
        await _finished(ctx, state, ok=False, summary="The model declined this request.")
        return {**update, "final": final, "pending": []}
    if review and not response.tool_calls:
        # Nothing chosen is "nothing left". What the router wrote meanwhile is not for the owner.
        return {**update, **await _close(ctx, state, parts)}
    if not response.tool_calls and not response.text.strip() and not parts:
        # A local model server sometimes returns nothing (a tool call it failed to parse). The empty
        # reply is dropped and the agent is asked once more; a second empty reply ends the turn.
        if not state.get("nudged") and not out_of_calls:
            stint.append(
                Message.user("[From the Meridian app: your reply arrived empty. Please answer again.]")
            )
            return {**update, "stint": stint, "nudged": True, "pending": []}
        final = "I couldn't produce a reply this time. Please try again."
        await ctx.transcript.add(assistant_entry(active, final, []))
        await _finished(ctx, state, ok=False, summary="The model returned an empty reply.")
        return {**update, "final": final, "pending": []}

    recorded = [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in response.tool_calls]
    await ctx.transcript.add(assistant_entry(active, response.text, recorded))
    stint.append(response.message)
    if response.tool_calls:
        if response.text.strip():
            # Text that came with tool calls was a preamble, not the reply.
            await ctx.recorder.emit("answer.reset", {"note": response.text.strip()})
        return {**update, "stint": stint, "pending": list(response.tool_calls)}

    await _finished(ctx, state, ok=True, summary="")
    text = response.text.strip()
    if text:
        # With nothing to add, the reply stays what the agent before wrote.
        parts.append(text)
    update |= {"stint": stint, "parts": parts, "shown": text or state.get("shown", "")}
    # A specialist's part is done: the router looks at the whole message again. Not when the
    # agent is waiting for the owner's answer (nothing can go on until they give it), and not when
    # the turn has no room for another agent. Conversation, and a router that answered itself, end
    # the turn.
    waiting = response.message.native.get(AWAITING) is True
    room = not out_of_calls and state.get("hand_overs", 0) < ctx.limits.hand_overs
    if active in DESK or waiting or not room:
        return {**update, **await _close(ctx, {**state, "shown": update["shown"]}, parts)}
    return {**update, **await _take_over(ctx, state, ROUTER.name)}


async def _close(ctx: RunContext, state: State, parts: list[str]) -> dict[str, Any]:
    """End the turn. The reply is what the last agent wrote, and the owner sees exactly that."""
    final = parts[-1] if parts else ""
    if final and state.get("shown", "") != final:
        await ctx.recorder.text(final)
        await ctx.recorder.flush()
    return {"final": final, "pending": []}


async def _take_over(ctx: RunContext, state: State, target: str) -> dict[str, Any]:
    """Control moves to ``target``. It reads this turn's work from the transcript, so it starts clean."""
    hops = state.get("hops", 0) + 1
    if target not in DESK:
        await ctx.recorder.emit("agent.started", {"agent": target, "call_id": f"{target}_{hops}", "goal": ""})
    _, current = split_turns(ctx)
    return {
        "active": target,
        "stint": [],
        "stint_from": len(current.work),
        "pending": [],
        "hops": hops,
        # A specialist was given the owner's message because something in it needs an account. Its
        # first step is one of its tools, or another agent for a piece that is not its own; it
        # replies or asks once it has looked. Free to reply at once, agents wrote what they had not
        # done: the tasks agent "I've booked the meeting", the people agent "the message has been
        # confirmed", and the router, reading that, took it as done. A turn the app started (a
        # card failed) has no message to act on: there the agent explains.
        "must_act": target not in DESK and current.user is not None,
        "absent": [],
        "nudged": False,
        "started": time.perf_counter(),
        "steps": 0,
    }


async def _finished(
    ctx: RunContext, state: State, *, ok: bool, summary: str, steps: int | None = None
) -> None:
    """Close the active agent's entry on the timeline (the router and conversation agent have none)."""
    active = state["active"]
    if active in DESK:
        return
    await ctx.recorder.emit(
        "agent.finished",
        {
            "agent": active,
            "call_id": f"{active}_{state.get('hops', 0)}",
            "ok": ok,
            "summary": summary[:400],
            "steps": steps if steps is not None else state.get("steps", 0) + 1,
            "ms": int((time.perf_counter() - state.get("started", time.perf_counter())) * 1000),
        },
    )


def _call_key(call: ToolCall) -> str:
    return f"{call.name} {json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"


def _preview(arguments: dict[str, Any]) -> str:
    text = json.dumps(arguments, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "..."


async def _search(ctx: RunContext, query: str) -> str:
    found = await ctx.transcript.search(query, 5)
    if not found:
        return "Nothing in this conversation matches."
    zone = window.zone_of(ctx.timezone)
    lines = []
    for entry in found:
        who = {"user": "Owner", "assistant": "Meridian", "event": "Update"}.get(entry.kind, entry.kind)
        when = f" ({window.stamp_now(entry.at, zone)})" if entry.at else ""
        lines.append(f"{who}{when}: {str(entry.data.get('text', ''))[:600]}")
    return "\n\n".join(lines)


async def tools_node(state: State, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    active = state["active"]
    pending = state.get("pending") or []
    agents = {a.name for a in await available_agents(ctx)}
    missing = {a.name for a in await unavailable_agents(ctx)}
    # Room for results: what the window still holds after the last request, shared between the calls.
    system = system_for(ctx, spec_of(active))
    review = reviewing(state)
    offered = await tools_for(ctx, active, review=review)
    room = prompt_room(ctx, active, system, offered)
    spent = state.get("used_chars", 0) - len(system) - window.tools_chars(offered)
    work = [c for c in pending if not window.passes_on(c.name)]
    share = max((room - spent) // max(len(work), 1) - 200, 1500)
    share = min(share, ctx.limits.tool_result_chars)

    results: list[ToolResult] = []
    recorded: list[dict[str, Any]] = []
    target: str | None = None
    absent: list[str] = []
    closed = False
    quoted: list[str] = []
    failures = dict(state.get("failures") or {})
    for call in pending:
        if window.passes_on(call.name):
            to = named_in(call)
            # Only the router, at the start of a turn, can pass a message to the conversation agent.
            reachable = agents - {active} - finished_on_turn(ctx)
            if active == ROUTER.name and not review:
                reachable = reachable | {FRONT.name}
            if call.name == NOTHING_LEFT and review:
                closed = True
                content, error = "The turn ends with what the last agent wrote.", False
            elif to in missing and target is not None:
                content, error = f"Already passing this to the {target} agent.", True
            elif to in missing and active == ROUTER.name:
                # The right agent for the work, and it cannot work. The conversation agent tells
                # the owner; no other agent is tried in its place.
                target, absent = FRONT.name, [to]
                content, error = (
                    f"The {to} agent is not available right now. Passed to the conversation agent, "
                    "which tells the owner.",
                    False,
                )
            elif to in missing:
                content, error = (
                    f"The {to} agent is not available right now: its part of the owner's accounts is "
                    "not connected or cannot be reached, and no other agent can do its work. That "
                    "piece of the message cannot be done now. Say so plainly in your reply, and that "
                    "nothing was sent, booked or changed for it.",
                    True,
                )
            elif to not in reachable:
                content, error = f"There is no {call.name} to pass this to.", True
            elif state.get("hand_overs", 0) >= ctx.limits.hand_overs:
                content, error = (
                    "This message can't be passed on again. Do what you can with your own tools, then "
                    "write to the owner.",
                    True,
                )
            elif target is not None:
                content, error = f"Already passing this to the {target} agent.", True
            else:
                target = to
                content, error = f"Passed to the {to} agent.", False
            results.append(ToolResult(call.id, content, error))
            recorded.append({"id": call.id, "name": call.name, "content": content, "error": error})
            continue
        await ctx.recorder.emit(
            "agent.tool", {"agent": active, "tool": call.name, "arguments": _preview(call.arguments)}
        )
        quoted, changed = [], False
        if call.name == SEARCH:
            content, error, untrusted, card = (
                await _search(ctx, str(call.arguments.get("query", ""))),
                False,
                False,
                None,
            )
        elif failures.get(key := _call_key(call), 0) >= REPEAT_FAILURES:
            # The same call with the same arguments fails the same way: stop the loop here.
            content, error, untrusted, card = (
                "This exact call has already failed with these arguments, and repeating it will not "
                "help. Change the arguments, use another tool, or tell the owner what went wrong.",
                True,
                False,
                None,
            )
        else:
            outcome = await ctx.tools.call(active, call.name, call.arguments)
            content, error = window.cap_result(outcome.content, share), outcome.is_error
            untrusted, card, quoted = outcome.untrusted, outcome.card, list(outcome.quoted)
            changed = outcome.changed
            if error:
                failures[key] = failures.get(key, 0) + 1
        results.append(ToolResult(call.id, content, error))
        recorded.append(
            {
                "id": call.id,
                "name": call.name,
                "content": content,
                "error": error,
                "untrusted": untrusted,
                "card": card,
                # Addresses this result holds only inside text other people wrote.
                **({"quoted": quoted} if quoted else {}),
                # The call changed something without a card (see ``acted_on_turn``).
                **({"changed": True} if changed else {}),
            }
        )
    await ctx.transcript.add(tools_entry(active, recorded))

    if target is None and closed:
        return {"failures": failures, **await _close(ctx, state, list(state.get("parts") or []))}
    if target is None:
        stint = [*(state.get("stint") or []), Message(role="user", tool_results=results)]
        return {"stint": stint, "pending": [], "failures": failures, "must_act": False}
    await _finished(ctx, state, ok=True, summary=f"Handed over to {target}.", steps=state.get("steps", 0))
    shown = state.get("shown", "")
    if review and shown:
        # Another agent continues and writes the reply: what the owner saw so far becomes a note
        # in the record that agent reads.
        await ctx.recorder.emit("answer.reset", {"note": ""})
        shown = ""
    return {
        **await _take_over(ctx, state, target),
        "absent": absent,
        "failures": failures,
        "shown": shown,
        # The router's first choice is where the turn starts; every later change of agent counts.
        "hand_overs": state.get("hand_overs", 0) + (0 if active == ROUTER.name and not review else 1),
    }


def after_agent(state: State) -> str:
    return END if state.get("final") is not None else ("tools" if state.get("pending") else "agent")


def after_tools(state: State) -> str:
    return END if state.get("final") is not None else "agent"


def build_graph() -> Any:
    graph = StateGraph(State, context_schema=RunContext)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", after_agent, ["tools", "agent", END])
    graph.add_conditional_edges("tools", after_tools, ["agent", END])
    return graph.compile()


_GRAPH: Any = None


async def run_turn(ctx: RunContext, *, first: str | None = None) -> str:
    """Answer the last thing in the transcript (the owner's message, or an event). Returns the reply.

    ``first``: give the message to this agent in place of the router's first choice. For evals: a
    message that starts at the wrong agent has to end up done all the same.
    """
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    with traced("turn", "CHAIN", **{"meridian.mode": ctx.gateway.mode.id}) as span:
        await roll_if_needed(ctx)
        start: State = {"active": ROUTER.name, "stint": [], "stint_from": 0, "started": time.perf_counter()}
        if first is not None:
            start = {**start, **await _take_over(ctx, start, first)}  # type: ignore[typeddict-item]
        # Each model call is two graph steps; the caps on calls and hand-overs end the turn long before.
        config = {"recursion_limit": ctx.limits.turn_calls * 4 + 10}
        result = await _GRAPH.ainvoke(start, context=ctx, config=config)
        final = str(result.get("final") or "")
        if (out := preview(final)) is not None:
            span.set_attribute("output.value", out)
        return final


__all__ = ["Entry", "build_graph", "build_view", "run_turn"]
