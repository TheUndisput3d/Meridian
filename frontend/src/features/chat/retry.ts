import type { ChatMessage, Mode } from "./types";

/**
 * The paid mode to offer "Retry in …" with, for an answer from a free mode that failed or had a
 * failed step. Prefers the server's default (when it is paid), then a Balanced mode.
 */
export function retryOffer(message: ChatMessage, modes: Mode[], defaultId: string | null): Mode | null {
  const meta = message.meta;
  const failed = !!meta.error || (meta.timeline ?? []).some((step) => step.ok === false);
  const from = modes.find((m) => m.id === meta.mode_id);
  if (!failed || !from || from.paid) return null;
  const paid = modes.filter((m) => m.paid && m.available);
  return (
    paid.find((m) => m.id === defaultId) ?? paid.find((m) => m.id.endsWith("balanced")) ?? paid[0] ?? null
  );
}
