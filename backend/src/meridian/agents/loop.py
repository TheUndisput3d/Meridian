"""A specialist agent's tool-use loop."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from meridian.agents.clock import date_guide
from meridian.agents.context import RunContext
from meridian.agents.specs import AgentSpec, prompt
from meridian.llm.types import ChatRequest, Message, ToolResult
from meridian.observability.tracing import preview, traced


@dataclass(frozen=True)
class SpecialistReport:
    agent: str
    text: str
    ok: bool
    steps: int


def _preview(arguments: dict) -> str:
    text = json.dumps(arguments, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "..."


# A goal that starts by writing or sending email.
MAIL_GOAL = re.compile(
    r"^\s*(email|e-mail|send|reply|draft|forward|compose|write (an |a )?(email|reply))\b", re.I
)
FOLLOW_THROUGH = (
    "The goal is to write an email, and no email has been prepared yet. Call the send or reply tool "
    "now with the recipients, a subject and the complete body. It only prepares a card: the owner "
    "approves it before anything is sent."
)
# A goal that changes the calendar (anywhere in it: "find a free hour and book it").
CALENDAR_GOAL = re.compile(
    r"\b(book|schedule|reschedule|set up|create|block|move|cancel|delete|mark it"
    r"|add (it|an event|a meeting))\b",
    re.I,
)
# A goal that changes the owner's tasks. These changes run without a card, so a stall is spotted by
# the tools called rather than by the cards prepared.
TASKS_GOAL = re.compile(r"\b(create|add|remind|mark|complete|tick|finish|delete|remove)\b", re.I)
TASKS_WRITES = frozenset({"tasks__create_task", "tasks__complete_task", "tasks__delete_task"})
TASKS_FOLLOW_THROUGH = (
    "The goal changes the owner's tasks, and no task has been created, completed or deleted yet. "
    "Call create_task, complete_task or delete_task now (find the task id and list id with "
    "list_tasks first if you need them). Don't report it as done until the tool has run."
)
CALENDAR_FOLLOW_THROUGH = (
    "The goal changes the calendar, and no change has been prepared yet. Call create_event, "
    "update_event or cancel_event now with the exact start, end, title and attendees (or the event "
    "id). It only prepares a card: the owner approves it before anything changes."
)


async def run_specialist(
    ctx: RunContext, spec: AgentSpec, goal: str, *, call_id: str, background: str = ""
) -> SpecialistReport:
    with traced(f"agent {spec.name}", "AGENT", **{"meridian.agent": spec.name, "input.value": preview(goal)}):
        return await _run_specialist(ctx, spec, goal, call_id=call_id, background=background)


async def _run_specialist(
    ctx: RunContext, spec: AgentSpec, goal: str, *, call_id: str, background: str = ""
) -> SpecialistReport:
    started = time.perf_counter()
    await ctx.recorder.emit("agent.started", {"agent": spec.name, "goal": goal, "call_id": call_id})
    tools = await ctx.tools.tools_for(spec.name)
    capabilities = ctx.gateway.model_for("specialist").capabilities
    system = prompt("specialist").format(title=spec.title, description=spec.description)
    task = f"{date_guide(ctx.now, ctx.timezone)}\n\nGoal: {goal}"
    if ctx.owner_note:
        task += f"\n\nWhat you know about the owner:\n{ctx.owner_note}"
    if background:
        task += f"\n\nResults from earlier steps, to use for this goal:\n\n{background}"
    messages = [Message.user(task)]
    steps = 0
    text = ""
    ok = True
    nudged = False
    # Small models often look up the recipient and then stop with "ready to send". Ask once more.
    follow_through = ""
    if spec.name == "mail" and MAIL_GOAL.match(goal):
        follow_through = FOLLOW_THROUGH
    elif spec.name == "calendar" and CALENDAR_GOAL.search(goal):
        follow_through = CALENDAR_FOLLOW_THROUGH
    elif spec.name == "tasks" and TASKS_GOAL.search(goal):
        follow_through = TASKS_FOLLOW_THROUGH
    called: set[str] = set()
    proposals_before = len(ctx.proposals)
    while True:
        steps += 1
        response = await ctx.call_model(
            spec.name,
            "specialist",
            ChatRequest(
                model="",
                system=system,
                messages=messages,
                tools=tools,
                max_tokens=ctx.limits.specialist_max_tokens,
                web_search=spec.native_web_search and capabilities.web_search,
            ),
        )
        messages.append(response.message)
        text = response.text
        if response.stop_reason == "refusal":
            text, ok = "The model declined this request.", False
            break
        if not response.tool_calls and not response.text.strip() and not nudged:
            # Small local models sometimes return nothing (a tool call the server failed to parse).
            # One nudge recovers most of these; a second empty reply ends the step.
            nudged = True
            messages.pop()  # the empty turn carries nothing, and some servers reject it
            messages.append(
                Message.user("Your reply was empty. Call the tool the goal needs, or report in text.")
            )
            continue
        if not response.tool_calls:
            if follow_through is TASKS_FOLLOW_THROUGH:
                stalled = not called & TASKS_WRITES
            else:
                stalled = len(ctx.proposals) == proposals_before
            stalled = stalled and steps < ctx.limits.specialist_steps
            if follow_through and stalled:
                messages.append(Message.user(follow_through))
                follow_through = ""
                continue
            break
        if steps >= ctx.limits.specialist_steps:
            # Out of steps: don't throw away what was found. Answer the pending calls as skipped and
            # ask once, with no tools, for a report of what is known and what is left undone.
            skipped = [
                ToolResult(c.id, "Not run: the step limit was reached.", True) for c in response.tool_calls
            ]
            messages.append(
                Message(
                    role="user",
                    tool_results=skipped,
                    text="You have no steps left. Report now, in text, what you found and what is not done.",
                )
            )
            final = await ctx.call_model(
                spec.name,
                "specialist",
                ChatRequest(
                    model="", system=system, messages=messages, max_tokens=ctx.limits.specialist_max_tokens
                ),
            )
            text = final.text.strip()
            ok = bool(text)
            text = (
                f"(Stopped at the step limit) {text}"
                if text
                else f"Stopped after {steps} steps without finishing."
            )
            break
        results = []
        for call in response.tool_calls:
            called.add(call.name)
            await ctx.recorder.emit(
                "agent.tool", {"agent": spec.name, "tool": call.name, "arguments": _preview(call.arguments)}
            )
            outcome = await ctx.tools.call(spec.name, call.name, call.arguments)
            content = outcome.content[: ctx.limits.tool_result_chars]
            results.append(ToolResult(call.id, content, outcome.is_error))
        messages.append(Message(role="user", tool_results=results))

    duration = int((time.perf_counter() - started) * 1000)
    await ctx.recorder.emit(
        "agent.finished",
        {
            "agent": spec.name,
            "call_id": call_id,
            "ok": ok,
            "summary": text[:400],
            "steps": steps,
            "ms": duration,
        },
    )
    return SpecialistReport(spec.name, text, ok, steps)
