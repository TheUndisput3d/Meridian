// Mirrors ProposalOut / ActionOut in backend/src/meridian/actions.

export type ProposalStatus =
  | "pending"
  | "approved"
  | "executing"
  | "succeeded"
  | "failed"
  | "unknown"
  | "rejected"
  | "replaced"
  | "expired";

export type Proposal = {
  id: string;
  conversation_id: string | null;
  run_id: string | null;
  agent: string;
  server: string;
  tool: string;
  kind: "email" | "event" | "event_update" | "event_cancel" | "action" | string;
  title: string;
  arguments: Record<string, unknown>;
  arguments_hash: string;
  version: number;
  context: Record<string, unknown>;
  untrusted_origin: boolean;
  origin_note: string;
  /** Notes from the reviewer: code checks and the reviewer model. */
  review?: ReviewFlag[];
  status: ProposalStatus;
  result: Record<string, unknown> | null;
  error: string | null;
  created_at: string;
  decided_at: string | null;
  executed_at: string | null;
};

export type ActionEntry = {
  id: string;
  proposal_id: string | null;
  conversation_id: string | null;
  server: string;
  tool: string;
  title: string;
  outcome: "succeeded" | "failed" | "unknown" | string;
  detail: Record<string, unknown>;
  approved: boolean;
  created_at: string;
  /** An automatic change with an exact inverse that has not been undone yet. */
  undoable: boolean;
};

export const IN_FLIGHT: ProposalStatus[] = ["approved", "executing", "unknown"];

export type ReviewFlag = { level: "warn" | "info"; text: string; by: "check" | "reviewer" };
