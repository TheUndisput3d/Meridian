import { describe, expect, it } from "vitest";
import { applyRunEvent, initialRunState, type RunState, timelineFromMeta } from "./run-state";

function replay(events: [string, Record<string, unknown>][]): RunState {
  return events.reduce((state, [type, data]) => applyRunEvent(state, type, data), initialRunState);
}

const started = ["run.started", { mode: "claude-balanced", label: "Claude Balanced", models: {} }] as [
  string,
  Record<string, unknown>,
];

describe("applyRunEvent", () => {
  it("accumulates streamed answer text", () => {
    const state = replay([started, ["message.delta", { text: "Hel" }], ["message.delta", { text: "lo" }]]);
    expect(state.phase).toBe("running");
    expect(state.mode?.label).toBe("Claude Balanced");
    expect(state.answer).toBe("Hello");
  });

  it("ignores deltas for other streams", () => {
    expect(replay([["message.delta", { text: "x", stream: "notes" }]]).answer).toBe("");
  });

  it("turns a preamble into a note when the orchestrator delegates", () => {
    const state = replay([
      started,
      ["message.delta", { text: "Checking your calendar." }],
      ["answer.reset", { note: "Checking your calendar." }],
      ["message.delta", { text: "You're free." }],
    ]);
    expect(state.answer).toBe("You're free.");
    expect(state.notes).toEqual(["Checking your calendar."]);
  });

  it("takes one agent's reply back without a note when the next agent writes it", () => {
    const state = replay([
      started,
      ["message.delta", { text: "The note to Maya is in the card below." }],
      ["answer.reset", { note: "" }],
      ["message.delta", { text: "The note to Maya is in the card below, and tomorrow is free." }],
    ]);
    expect(state.answer).toBe("The note to Maya is in the card below, and tomorrow is free.");
    expect(state.notes).toEqual([]);
  });

  it("tracks parallel delegations by call id, including tools and outcome", () => {
    const state = replay([
      started,
      ["agent.started", { agent: "calendar", goal: "tomorrow", call_id: "a" }],
      ["agent.started", { agent: "mail", goal: "Dana", call_id: "b" }],
      ["agent.tool", { agent: "calendar", tool: "calendar__list_events" }],
      ["agent.finished", { agent: "mail", call_id: "b", ok: true, summary: "1 email", ms: 40 }],
      ["agent.finished", { agent: "calendar", call_id: "a", ok: false, summary: "API down", ms: 900 }],
    ]);
    expect(state.timeline).toEqual([
      {
        id: "a",
        agent: "calendar",
        goal: "tomorrow",
        tools: ["calendar__list_events"],
        status: "failed",
        summary: "API down",
        ms: 900,
      },
      { id: "b", agent: "mail", goal: "Dana", tools: [], status: "ok", summary: "1 email", ms: 40 },
    ]);
  });

  it("starts over when a retried run starts again", () => {
    const state = replay([
      started,
      ["message.delta", { text: "partial" }],
      ["run.retrying", { attempt: 1 }],
      started,
      ["message.delta", { text: "fresh" }],
    ]);
    expect(state.answer).toBe("fresh");
    expect(state.retrying).toBe(false);
  });

  it("records the terminal outcome", () => {
    expect(replay([started, ["run.finished", {}]]).phase).toBe("succeeded");
    expect(replay([started, ["run.cancelled", {}]]).phase).toBe("cancelled");
    const failed = replay([started, ["run.failed", { error: "Daily spending cap reached", kind: "budget" }]]);
    expect(failed.phase).toBe("failed");
    expect(failed.error).toEqual({ message: "Daily spending cap reached", kind: "budget" });
  });

  it("keeps the completed message", () => {
    const state = replay([
      started,
      ["message.completed", { id: "m1", content: "Done.", meta: { duration_ms: 5 } }],
    ]);
    expect(state.answer).toBe("Done.");
    expect(state.completed).toEqual({ id: "m1", content: "Done.", meta: { duration_ms: 5 } });
  });

  it("ignores unknown events", () => {
    expect(replay([["something.new", { x: 1 }]])).toEqual(initialRunState);
  });
});

describe("timelineFromMeta", () => {
  it("converts the stored timeline into display entries", () => {
    expect(
      timelineFromMeta([{ agent: "mail", goal: "g", tools: ["gmail__search"], ok: true, ms: 12 }]),
    ).toEqual([
      {
        id: "mail-0",
        agent: "mail",
        goal: "g",
        tools: ["gmail__search"],
        status: "ok",
        summary: undefined,
        ms: 12,
      },
    ]);
    expect(timelineFromMeta(undefined)).toEqual([]);
  });
});

describe("proposals", () => {
  it("collects proposals announced during a run, once each", async () => {
    const { applyRunEvent, initialRunState } = await import("./run-state");
    const proposal = { id: "p1", title: "Email to dana@acme.example: Running late" };
    let state = applyRunEvent(initialRunState, "proposal.created", proposal);
    state = applyRunEvent(state, "proposal.created", proposal);
    expect(state.proposals.map((p) => p.id)).toEqual(["p1"]);
    expect(applyRunEvent(state, "run.started", {}).proposals).toEqual([]);
  });

  it("marks a card as replaced when an agent supersedes it", async () => {
    const { applyRunEvent, initialRunState } = await import("./run-state");
    let state = applyRunEvent(initialRunState, "proposal.created", { id: "p1", status: "pending" });
    state = applyRunEvent(state, "proposal.created", { id: "p2", status: "pending" });
    state = applyRunEvent(state, "proposal.updated", { id: "p1", status: "replaced" });
    expect(state.proposals.map((p) => [p.id, p.status])).toEqual([
      ["p1", "replaced"],
      ["p2", "pending"],
    ]);
    // An update for a card from an earlier turn changes nothing here.
    expect(
      applyRunEvent(state, "proposal.updated", { id: "old", status: "replaced" }).proposals,
    ).toHaveLength(2);
  });
});
