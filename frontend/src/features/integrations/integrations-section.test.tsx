import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Integration } from "./api";
import { IntegrationsSection } from "./integrations-section";

const notes: Integration = {
  id: "11111111-1111-1111-1111-111111111111",
  name: "x_notes",
  title: "Notes",
  url: "https://notes.example/mcp",
  has_token: true,
  trust: "untrusted",
  enabled: true,
  status: "needs_review",
  tools: [
    {
      name: "search_notes",
      title: "",
      description: "Search the owner's notes.",
      read_only: true,
      destructive: null,
      open_world: null,
      needs_approval: false,
    },
    {
      name: "add_note",
      title: "",
      description: "Add a note.",
      read_only: false,
      destructive: false,
      open_world: false,
      needs_approval: true,
    },
  ],
  fingerprint: "f".repeat(64),
  last_error: null,
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function renderSection(list: Integration[]) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/integrations" && method === "GET") return json(list);
    if (url === "/api/integrations" && method === "POST") return json({ ...notes, id: "new" }, 201);
    return json({ ...notes, status: "approved" });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <IntegrationsSection />
    </QueryClientProvider>,
  );
  return calls;
}

afterEach(() => vi.restoreAllMocks());

describe("IntegrationsSection", () => {
  it("shows every tool's description and what will need approval before approving", async () => {
    const calls = renderSection([notes]);
    const card = await screen.findByRole("article", { name: "Notes" });
    expect(within(card).getByText("Review its tools")).toBeInTheDocument();
    const tools = within(card).getByRole("list", { name: "Tools of Notes" });
    expect(within(tools).getByText("Search the owner's notes.")).toBeInTheDocument();
    expect(within(tools).getByText("asks you first")).toBeInTheDocument();
    expect(within(tools).getByText("runs automatically")).toBeInTheDocument();

    await userEvent.click(within(card).getByRole("button", { name: /Approve these 2 tools/ }));
    const approve = calls.find((c) => c.url.endsWith("/approve"));
    expect(approve?.body).toEqual({ fingerprint: notes.fingerprint });
  });

  it("explains a server whose tools changed and offers no approval while it errors", async () => {
    renderSection([
      {
        ...notes,
        status: "changed",
        fingerprint: "",
        last_error: "Its tools changed since you approved them.",
      },
    ]);
    const card = await screen.findByRole("article", { name: "Notes" });
    expect(within(card).getByText("Tools changed: off")).toBeInTheDocument();
    expect(within(card).getByText(/changed since you approved/)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Check again" })).toBeInTheDocument();
  });

  it("adds a server as untrusted and sends the token only on submit", async () => {
    const calls = renderSection([]);
    const form = await screen.findByRole("form", { name: "Add an MCP server" });
    await userEvent.type(within(form).getByLabelText("Name"), "GitHub");
    await userEvent.type(within(form).getByLabelText("Streamable HTTP URL"), "https://gh.example/mcp");
    await userEvent.type(within(form).getByLabelText("Bearer token (optional)"), "tok");
    await userEvent.click(within(form).getByRole("button", { name: /Connect/ }));
    const add = calls.find((c) => c.method === "POST" && c.url === "/api/integrations");
    expect(add?.body).toEqual({
      title: "GitHub",
      url: "https://gh.example/mcp",
      token: "tok",
      trust: "untrusted",
    });
  });

  it("asks before removing", async () => {
    const calls = renderSection([{ ...notes, status: "approved" }]);
    const card = await screen.findByRole("article", { name: "Notes" });
    await userEvent.click(within(card).getByRole("button", { name: "Remove Notes" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(within(card).getByRole("button", { name: "Remove for good" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(true);
  });
});
