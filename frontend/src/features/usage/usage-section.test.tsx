import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Usage } from "./api";
import { compact, UsageSection, usd } from "./usage-section";

const days = Array.from({ length: 30 }, (_, i) => ({
  day: new Date(Date.UTC(2026, 10, 12 + i)).toISOString().slice(0, 10), // 2026-11-12 … 2026-12-11
  cost_usd: i === 29 ? "0.120000" : "0",
  calls: i === 29 ? 12 : i % 3,
  tokens: 1000 * i,
}));

const usage: Usage = {
  today: { spent_usd: "1.900000", cap_usd: "2.00" },
  month: { spent_usd: "3.000000", cap_usd: "20.00" },
  per_run_cap_usd: "0.50",
  days,
  models: [
    {
      model: "claude-haiku-5-5",
      label: "Claude Haiku 5.5",
      provider: "anthropic",
      paid: true,
      calls: 40,
      errors: 0,
      input_tokens: 120_000,
      output_tokens: 8_000,
      cache_read_tokens: 0,
      cost_usd: "0.016000",
      avg_latency_ms: 1200,
    },
    {
      model: "qwen3:4b-instruct",
      label: "Qwen3 4B Instruct",
      provider: "ollama",
      paid: false,
      calls: 9,
      errors: 2,
      input_tokens: 30_000,
      output_tokens: 2_000,
      cache_read_tokens: 0,
      cost_usd: "0",
      avg_latency_ms: null,
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

function renderSection(body: Usage) {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } }),
  );
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <UsageSection />
    </QueryClientProvider>,
  );
}

describe("UsageSection", () => {
  it("shows spend against each cap", async () => {
    renderSection(usage);
    const today = await screen.findByRole("meter", { name: "Today spend" });
    expect(today).toHaveAttribute("value", "1.9");
    expect(today).toHaveAttribute("max", "2");
    expect(screen.getByText("$1.90")).toBeInTheDocument();
    expect(screen.getByText(/each run is also capped at \$0\.50/)).toBeInTheDocument();
  });

  it("charts thirty days and lists models with failures and free local calls", async () => {
    renderSection(usage);
    const chart = await screen.findByRole("list", { name: /per day/ });
    expect(within(chart).getAllByRole("listitem")).toHaveLength(30);
    expect(within(chart).getByLabelText("2026-12-11: 12 calls, 29K tokens, $0.12")).toBeInTheDocument();
    const local = screen.getByText("Qwen3 4B Instruct").closest("tr") as HTMLElement;
    expect(within(local).getByText("free")).toBeInTheDocument();
    expect(within(local).getByText("(2 failed)")).toBeInTheDocument();
    expect(within(local).getByText("–")).toBeInTheDocument();
  });

  it("formats small amounts without rounding them to zero", () => {
    expect(usd("0")).toBe("$0");
    expect(usd("0.0042")).toBe("$0.0042");
    expect(usd(1.5)).toBe("$1.50");
    expect(compact(128_000)).toBe("128K");
  });
});
