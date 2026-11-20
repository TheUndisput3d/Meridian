import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConversationPage, NewChatPage } from "./chat-page";
import type { ConversationDetail, ModesResponse } from "./types";

class FakeEventSource {
  static CLOSED = 2;
  static instances: FakeEventSource[] = [];
  readyState = 1;
  onerror: (() => void) | null = null;
  listeners = new Map<string, ((event: MessageEvent) => void)[]>();
  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, listener: (event: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  close() {
    this.readyState = FakeEventSource.CLOSED;
  }
  emit(type: string, data: unknown) {
    for (const listener of this.listeners.get(type) ?? []) {
      listener(new MessageEvent(type, { data: JSON.stringify(data) }));
    }
  }
}

const MODES: ModesResponse = {
  default: "open-local",
  modes: [
    {
      id: "claude-balanced",
      label: "Claude Balanced",
      group: "Claude",
      description: "Everyday use",
      paid: true,
      strategy: "agentic",
      available: false,
      unavailable_reason: "Set ANTHROPIC_API_KEY to use this mode.",
      models: { orchestrator: "Claude Sonnet 5.5", specialist: "Claude Haiku 5.5" },
    },
    {
      id: "open-local",
      label: "Open (local)",
      group: "Open source",
      description: "Free and private",
      paid: false,
      strategy: "scaffolded",
      available: true,
      unavailable_reason: null,
      models: { orchestrator: "Qwen3 1.7B", specialist: "Qwen3 1.7B" },
    },
  ],
};

const conversation = (overrides: Partial<ConversationDetail> = {}): ConversationDetail => ({
  id: "c1",
  title: "Plans",
  mode_id: "open-local",
  created_at: "2026-12-11T09:00:00Z",
  updated_at: "2026-12-11T09:00:00Z",
  proposals: [],
  messages: [
    {
      id: "u1",
      role: "user",
      content: "What's tomorrow look like?",
      run_id: "r1",
      meta: {},
      created_at: "2026-12-11T09:00:00Z",
    },
  ],
  active_run: { id: "r1", status: "queued", mode_id: "open-local", error: null },
  ...overrides,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

type Handler = (init?: RequestInit) => Response;

function mockApi(routes: Record<string, Handler>) {
  const calls: { url: string; method: string; body?: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const handler = routes[`${method} ${url}`];
    if (!handler) throw new Error(`Unexpected ${method} ${url}`);
    return handler(init);
  });
  return calls;
}

function renderWithClient(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ConversationPage", () => {
  it("streams the agent timeline and answer, then shows the stored message", async () => {
    let detail = conversation();
    mockApi({
      "GET /api/modes": () => json(MODES),
      "GET /api/conversations/c1": () => json(detail),
      "GET /api/conversations": () => json([]),
    });
    renderWithClient(<ConversationPage conversationId="c1" />);

    expect(await screen.findByText("What's tomorrow look like?")).toBeInTheDocument();
    const stream = FakeEventSource.instances.at(-1);
    expect(stream?.url).toBe("/api/runs/r1/events");
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

    act(() => {
      stream?.emit("run.started", {
        mode: "open-local",
        label: "Open (local)",
        strategy: "scaffolded",
        models: {},
      });
      stream?.emit("agent.started", { agent: "calendar", goal: "Events on 2026-12-12", call_id: "a" });
      stream?.emit("agent.tool", { agent: "calendar", tool: "calendar__list_events" });
    });
    const live = screen.getByRole("article", { name: "Meridian (working)" });
    expect(within(live).getByText("Events on 2026-12-12")).toBeInTheDocument();
    expect(within(live).getByText("list events")).toBeInTheDocument();

    act(() => {
      stream?.emit("agent.finished", {
        agent: "calendar",
        call_id: "a",
        ok: true,
        summary: "1 event",
        ms: 1200,
      });
      stream?.emit("message.delta", { text: "You have **Standup** at 9." });
    });
    expect(within(live).getByText("Standup").tagName).toBe("STRONG");
    expect(within(live).getByText("1.2 s")).toBeInTheDocument();

    detail = conversation({
      active_run: null,
      messages: [
        ...conversation().messages,
        {
          id: "a1",
          role: "assistant",
          content: "You have **Standup** at 9.",
          run_id: "r1",
          created_at: "2026-12-11T09:00:05Z",
          meta: {
            agents: { orchestrator: { model: "Qwen3 1.7B", calls: 2, ms: 3000 } },
            usage: { input_tokens: 1500, output_tokens: 40, cost_usd: "0.000000", model_calls: 2 },
            duration_ms: 4100,
            timeline: [
              {
                agent: "calendar",
                goal: "Events on 2026-12-12",
                tools: ["calendar__list_events"],
                ok: true,
                ms: 1200,
              },
            ],
          },
        },
      ],
    });
    await act(async () => {
      stream?.emit("run.finished", {});
    });

    const stored = await screen.findByRole("article", { name: "Meridian" });
    expect(stream?.readyState).toBe(FakeEventSource.CLOSED);
    expect(within(stored).getByText("Used 1 agent · 1 tool call")).toBeInTheDocument();
    expect(within(stored).getByText("Qwen3 1.7B")).toBeInTheDocument();
    expect(within(stored).getByText("1.5k in · 40 out")).toBeInTheDocument();
    expect(within(stored).getByText("free")).toBeInTheDocument();
    expect(screen.queryByRole("article", { name: "Meridian (working)" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send message" })).toBeInTheDocument();
  });

  it("shows why a run failed", async () => {
    mockApi({
      "GET /api/modes": () => json(MODES),
      "GET /api/conversations/c1": () => json(conversation()),
      "GET /api/conversations": () => json([]),
    });
    renderWithClient(<ConversationPage conversationId="c1" />);
    await screen.findByText("What's tomorrow look like?");
    act(() => {
      FakeEventSource.instances
        .at(-1)
        ?.emit("run.failed", { error: "Daily spending cap of $2.00 reached.", kind: "budget" });
    });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Daily spending cap of $2.00 reached.");
    expect(alert).toHaveTextContent("BUDGET_DAILY_USD");
  });

  it("stops the active run", async () => {
    const calls = mockApi({
      "GET /api/modes": () => json(MODES),
      "GET /api/conversations/c1": () => json(conversation()),
      "POST /api/runs/r1/cancel": () =>
        json({ id: "r1", status: "running", mode_id: "open-local", error: null }),
    });
    renderWithClient(<ConversationPage conversationId="c1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/runs/r1/cancel")).toBe(true);
  });

  it("shows a not-found state for a deleted conversation", async () => {
    mockApi({
      "GET /api/modes": () => json(MODES),
      "GET /api/conversations/c1": () => json({ title: "Not found", status: 404 }, 404),
    });
    renderWithClient(<ConversationPage conversationId="c1" />);
    expect(await screen.findByRole("heading", { name: "Conversation not found" })).toBeInTheDocument();
  });
});

describe("NewChatPage", () => {
  it("starts a conversation in the available default mode", async () => {
    const calls = mockApi({
      "GET /api/modes": () => json(MODES),
      "POST /api/conversations": () =>
        json({ ...conversation(), messages: undefined, active_run: undefined }, 201),
      "POST /api/conversations/c1/messages": () =>
        json({ message: conversation().messages[0], run: conversation().active_run }, 202),
      "GET /api/conversations": () => json([]),
    });
    const onStarted = vi.fn();
    renderWithClient(<NewChatPage onStarted={onStarted} />);

    expect(await screen.findByRole("button", { name: "Model mode: Open (local)" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Book 30 minutes with Sam/ }));
    expect(screen.getByLabelText("Message")).toHaveValue("Book 30 minutes with Sam next week, afternoons.");
    await userEvent.type(screen.getByLabelText("Message"), "{Enter}");

    await vi.waitFor(() => expect(onStarted).toHaveBeenCalledWith("c1"));
    const sent = calls.find((c) => c.url === "/api/conversations/c1/messages");
    expect(sent?.body).toEqual({
      content: "Book 30 minutes with Sam next week, afternoons.",
      mode_id: "open-local",
    });
  });

  it("does not send an empty message", async () => {
    mockApi({ "GET /api/modes": () => json(MODES) });
    renderWithClient(<NewChatPage onStarted={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Send message" })).toBeDisabled();
  });
});
