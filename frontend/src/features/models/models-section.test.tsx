import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ModelsResponse } from "./api";
import { ModelsSection } from "./models-section";

const data: ModelsResponse = {
  models: [
    {
      id: "qwen3:4b-instruct",
      label: "Qwen3 4B",
      provider: "ollama",
      paid: false,
      tool_calling: "weak",
      available: true,
    },
    {
      id: "qwen3:1.7b",
      label: "Qwen3 1.7B",
      provider: "ollama",
      paid: false,
      tool_calling: "weak",
      available: true,
    },
    {
      id: "claude-haiku-5-5",
      label: "Claude Haiku 5.5",
      provider: "anthropic",
      paid: true,
      tool_calling: "strong",
      available: false,
    },
  ],
  modes: [
    {
      id: "open-local",
      label: "Open (local)",
      roles: [
        { role: "orchestrator", configured: "qwen3:4b-instruct", override: null },
        { role: "specialist", configured: "qwen3:4b-instruct", override: "qwen3:1.7b" },
        { role: "reviewer", configured: "qwen3:4b-instruct", override: null },
      ],
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

function renderSection() {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    calls.push({
      url,
      method: init?.method ?? "GET",
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    return new Response(JSON.stringify(data), { headers: { "content-type": "application/json" } });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ModelsSection />
    </QueryClientProvider>,
  );
  return calls;
}

describe("ModelsSection", () => {
  it("shows each role's model, marks defaults and models that aren't set up", async () => {
    renderSection();
    const specialists = await screen.findByLabelText(/Specialists/);
    expect(specialists).toHaveValue("qwen3:1.7b");
    expect(screen.getByLabelText(/Reviewer/)).toHaveValue("qwen3:4b-instruct");
    const haiku = within(specialists).getByRole("option", { name: /Claude Haiku 5.5 · paid · not set up/ });
    expect(haiku).toBeDisabled();
    expect(within(specialists).getByRole("option", { name: "Qwen3 4B (default)" })).toBeInTheDocument();
    expect(screen.getByText("Changed: Open (local)")).toBeInTheDocument();
  });

  it("saves a choice and clears it when the default is picked again", async () => {
    const calls = renderSection();
    await userEvent.selectOptions(await screen.findByLabelText(/Reviewer/), "qwen3:1.7b");
    await userEvent.selectOptions(screen.getByLabelText(/Specialists/), "qwen3:4b-instruct");
    const puts = calls.filter((c) => c.method === "PUT");
    expect(puts.map((c) => [c.url, c.body])).toEqual([
      ["/api/models/overrides/open-local", { reviewer: "qwen3:1.7b" }],
      ["/api/models/overrides/open-local", { specialist: null }],
    ]);
  });
});
