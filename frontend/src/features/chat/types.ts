// Mirrors the chat API in backend/src/meridian/conversations/routes.py.
import type { Proposal } from "@/features/actions/types";

export type Mode = {
  id: string;
  label: string;
  group: string;
  description: string;
  paid: boolean;
  available: boolean;
  unavailable_reason: string | null;
  models: Record<string, string>;
};

export type ModesResponse = { default: string | null; modes: Mode[] };

export type Conversation = {
  id: string;
  title: string;
  mode_id: string | null;
  created_at: string;
  updated_at: string;
};

export type StoredTimelineEntry = {
  agent: string;
  goal: string;
  tools: string[];
  ok?: boolean;
  summary?: string;
  ms?: number | null;
  steps?: number | null;
};

export type MessageMeta = {
  mode_id?: string;
  agents?: Record<string, { model: string; calls: number; ms: number }>;
  usage?: { input_tokens: number; output_tokens: number; cost_usd: string; model_calls: number };
  duration_ms?: number;
  timeline?: StoredTimelineEntry[];
  error?: { message: string; kind: string | null };
  cancelled?: boolean;
};

export type ChatMessage = {
  id: string;
  /** "event": something that happened outside a turn (an approved action failed), which the
   * assistant then answers. */
  role: "user" | "assistant" | "event";
  content: string;
  run_id: string | null;
  meta: MessageMeta;
  created_at: string;
};

export type Run = { id: string; status: string; mode_id: string; error: string | null };

export type ConversationDetail = Conversation & {
  messages: ChatMessage[];
  active_run: Run | null;
  proposals: Proposal[];
};

export type SendResult = { message: ChatMessage; run: Run };
