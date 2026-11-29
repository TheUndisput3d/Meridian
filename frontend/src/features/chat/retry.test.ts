import { describe, expect, it } from "vitest";
import { retryOffer } from "./retry";
import type { ChatMessage, Mode } from "./types";

const mode = (id: string, paid: boolean, available = true): Mode => ({
  id,
  label: id,
  group: "g",
  description: "",
  paid,
  strategy: "agentic",
  available,
  unavailable_reason: null,
  models: {},
});
const MODES = [mode("claude-max", true), mode("claude-balanced", true), mode("open-local", false)];
const answer = (meta: ChatMessage["meta"]): ChatMessage => ({
  id: "m",
  role: "assistant",
  content: "",
  run_id: "r",
  meta,
  created_at: "2026-12-11T00:00:00Z",
});
const step = { agent: "mail", goal: "g", tools: [] as string[] };
const failedStep = [{ ...step, ok: false }];

describe("retryOffer", () => {
  it("offers a paid mode after a failed local run or step", () => {
    const failed = answer({ mode_id: "open-local", error: { message: "x", kind: "timeout" } });
    expect(retryOffer(failed, MODES, null)?.id).toBe("claude-balanced");
    expect(retryOffer(answer({ mode_id: "open-local", timeline: failedStep }), MODES, "claude-max")?.id).toBe(
      "claude-max",
    );
  });

  it("offers nothing for good answers, paid modes, or without a usable paid mode", () => {
    expect(
      retryOffer(answer({ mode_id: "open-local", timeline: [{ ...step, ok: true }] }), MODES, null),
    ).toBe(null);
    expect(retryOffer(answer({ mode_id: "claude-balanced", timeline: failedStep }), MODES, null)).toBe(null);
    const locked = [mode("claude-balanced", true, false), mode("open-local", false)];
    expect(retryOffer(answer({ mode_id: "open-local", timeline: failedStep }), locked, null)).toBe(null);
  });
});
