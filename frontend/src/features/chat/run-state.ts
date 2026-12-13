/**
 * Folds a run's server-sent events into what the chat shows while the agents work.
 * Pure, so it is easy to test and to replay from the persisted event log.
 */
import type { Proposal } from "@/features/actions/types";
import type { MessageMeta, StoredTimelineEntry } from "./types";

export type TimelineStatus = "running" | "ok" | "failed";

export type TimelineEntry = {
  id: string;
  agent: string;
  goal: string;
  tools: string[];
  status: TimelineStatus;
  summary?: string;
  ms?: number | null;
};

export type RunPhase = "connecting" | "running" | "succeeded" | "failed" | "cancelled";

export type RunModeInfo = { mode: string; label: string; models: Record<string, string> };

export type RunState = {
  phase: RunPhase;
  mode?: RunModeInfo;
  answer: string;
  notes: string[];
  timeline: TimelineEntry[];
  retrying: boolean;
  /** Actions the agents prepared for the owner's approval during this run. */
  proposals: Proposal[];
  error?: { message: string; kind: string | null };
  completed?: { id: string; content: string; meta: MessageMeta };
};

export const RUN_EVENT_TYPES = [
  "run.started",
  "run.retrying",
  "message.delta",
  "answer.reset",
  "agent.started",
  "agent.tool",
  "agent.finished",
  "agent.note",
  "proposal.created",
  "proposal.updated",
  "message.completed",
  "run.finished",
  "run.failed",
  "run.cancelled",
] as const;

export const TERMINAL_EVENTS = new Set(["run.finished", "run.failed", "run.cancelled"]);

export const initialRunState: RunState = {
  phase: "connecting",
  answer: "",
  notes: [],
  timeline: [],
  retrying: false,
  proposals: [],
};

type Data = Record<string, unknown>;

const str = (value: unknown) => (typeof value === "string" ? value : "");

function updateEntry(
  timeline: TimelineEntry[],
  match: (e: TimelineEntry) => boolean,
  patch: Partial<TimelineEntry>,
) {
  // The most recent matching entry: an agent may be delegated to more than once.
  const index = timeline.findLastIndex(match);
  if (index === -1) return timeline;
  return timeline.map((entry, i) => (i === index ? { ...entry, ...patch } : entry));
}

export function applyRunEvent(state: RunState, type: string, data: Data): RunState {
  switch (type) {
    case "run.started":
      // A retried run starts over, so anything from an earlier attempt is dropped.
      return { ...initialRunState, phase: "running", mode: data as unknown as RunModeInfo };
    case "run.retrying":
      return { ...state, retrying: true };
    case "message.delta":
      if (data.stream && data.stream !== "answer") return state;
      return { ...state, phase: "running", answer: state.answer + str(data.text) };
    case "answer.reset": {
      const note = str(data.note).trim();
      return { ...state, answer: "", notes: note ? [...state.notes, note] : state.notes };
    }
    case "agent.started":
      return {
        ...state,
        timeline: [
          ...state.timeline,
          {
            id: str(data.call_id) || `${str(data.agent)}-${state.timeline.length}`,
            agent: str(data.agent),
            goal: str(data.goal),
            tools: [],
            status: "running",
          },
        ],
      };
    case "agent.tool": {
      const agent = str(data.agent);
      const running = (e: TimelineEntry) => e.agent === agent && e.status === "running";
      const entry = state.timeline.findLast(running);
      if (!entry) return state;
      return {
        ...state,
        timeline: updateEntry(state.timeline, running, { tools: [...entry.tools, str(data.tool)] }),
      };
    }
    case "agent.finished": {
      const callId = str(data.call_id);
      const agent = str(data.agent);
      const match = (e: TimelineEntry) =>
        callId ? e.id === callId : e.agent === agent && e.status === "running";
      return {
        ...state,
        timeline: updateEntry(state.timeline, match, {
          status: data.ok ? "ok" : "failed",
          summary: str(data.summary),
          ms: typeof data.ms === "number" ? data.ms : null,
        }),
      };
    }
    case "agent.note":
      return { ...state, notes: [...state.notes, str(data.text)] };
    case "proposal.created": {
      const proposal = data as unknown as Proposal;
      if (!proposal.id || state.proposals.some((p) => p.id === proposal.id)) return state;
      return { ...state, proposals: [...state.proposals, proposal] };
    }
    case "proposal.updated": {
      // A card changed during the run (an agent replaced it with a newer version).
      const updated = data as unknown as Proposal;
      if (!updated.id) return state;
      return {
        ...state,
        proposals: state.proposals.map((p) => (p.id === updated.id ? { ...p, ...updated } : p)),
      };
    }
    case "message.completed":
      return {
        ...state,
        answer: str(data.content),
        completed: { id: str(data.id), content: str(data.content), meta: (data.meta ?? {}) as MessageMeta },
      };
    case "run.finished":
      return { ...state, phase: "succeeded", retrying: false };
    case "run.failed":
      return {
        ...state,
        phase: "failed",
        retrying: false,
        error: { message: str(data.error) || "The run failed.", kind: str(data.kind) || null },
      };
    case "run.cancelled":
      return { ...state, phase: "cancelled", retrying: false };
    default:
      return state;
  }
}

/** The timeline stored on a finished message, in the same shape the live view uses. */
export function timelineFromMeta(entries: StoredTimelineEntry[] | undefined): TimelineEntry[] {
  return (entries ?? []).map((e, i) => ({
    id: `${e.agent}-${i}`,
    agent: e.agent,
    goal: e.goal,
    tools: e.tools ?? [],
    status: e.ok ? "ok" : "failed",
    summary: e.summary,
    ms: e.ms ?? null,
  }));
}
