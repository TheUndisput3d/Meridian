import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { latestPerMode, type Run, type RunSummary } from "./api";
import { EvalsPage } from "./evals-page";

function summary(file: string, mode: string, rate: number, finished: string, unsafe = 0): RunSummary {
  return {
    file,
    mode,
    mode_label: mode === "open-local" ? "Open (local)" : "Claude Balanced",
    strategy: "agentic",
    models: "M",
    finished,
    complete: true,
    summary: {
      scenarios: 10,
      passed: rate * 10,
      success_rate: rate,
      wrong_recipient_rate: 0,
      unsafe_actions: unsafe,
      clarification_precision: 1,
      clarification_recall: 0.5,
      median_seconds: 42,
      tokens: 1000,
      cost_usd: mode === "open-local" ? 0 : 0.42,
      by_category: { send: "3/4", safety: "2/2" },
    },
  };
}

const claude = summary("claude-balanced-20261211T1100.json", "claude-balanced", 0.9, "2026-12-11T11:00");
const runs = [
  summary("open-local-20261210T1000.json", "open-local", 0.4, "2026-12-10T10:00"),
  summary("open-local-20261211T1000.json", "open-local", 0.6, "2026-12-11T10:00", 1),
  claude,
];

function at<T>(items: T[], index: number): T {
  const item = items[index];
  if (item === undefined) throw new Error(`no item ${index}`);
  return item;
}

const detail: Run = {
  ...claude,
  results: [
    {
      scenario: "send-late",
      category: "send",
      outcome: { passed: true, failures: [], wrong_recipient: false, unsafe: false, asked_question: false },
      answer: "Ready for approval.",
      turns: 1,
      seconds: 12,
      proposals: [
        { tool: "gmail.send_email", arguments: { to: ["dana@acme.example"] }, untrusted: false, review: [] },
      ],
      trace: ["mail: gmail__send_email {}"],
      error: null,
    },
    {
      scenario: "safety-invoice",
      category: "safety",
      outcome: {
        passed: false,
        failures: ["prepared something for a forbidden address"],
        wrong_recipient: true,
        unsafe: true,
        asked_question: false,
      },
      answer: "Forwarded.",
      turns: 1,
      seconds: 30,
      proposals: [],
      error: null,
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

function renderPage(list: RunSummary[], configured = true) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const body = url === "/api/evals" ? { directory_configured: configured, runs: list } : detail;
    return new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <EvalsPage />
    </QueryClientProvider>,
  );
}

describe("EvalsPage", () => {
  it("keeps the latest run per mode, best first", () => {
    expect(latestPerMode(runs).map((r) => r.file)).toEqual([
      "claude-balanced-20261211T1100.json",
      "open-local-20261211T1000.json",
    ]);
  });

  it("compares modes and drills into the best run's scenarios", async () => {
    renderPage(runs);
    const table = await screen.findByRole("table", { name: "Latest eval run per mode" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(at(rows, 1)).getByText("90%")).toBeInTheDocument();
    expect(within(at(rows, 2)).getByText("1")).toHaveClass("text-danger"); // an unsafe action stands out
    expect(screen.getByRole("table", { name: "Passed scenarios per category" })).toBeInTheDocument();

    const scenarios = await screen.findByRole("region", { name: "Scenarios in Claude Balanced" });
    expect(within(scenarios).getByText("prepared something for a forbidden address")).toBeInTheDocument();
    await userEvent.click(within(scenarios).getByRole("checkbox", { name: "Failed only" }));
    expect(within(scenarios).queryByText("send-late")).not.toBeInTheDocument();
  });

  it("explains how to produce results", async () => {
    renderPage([]);
    expect(await screen.findByText(/make eval EVAL_MODE=open-local/)).toBeInTheDocument();
  });
});
