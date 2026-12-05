import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { TokensResponse } from "./api";
import { claudeCodeCommand, TokensSection } from "./tokens-section";

const URL = "http://localhost:8080/api/mcp";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function renderSection(list: TokensResponse) {
  const calls: { url: string; method: string }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    const method = init?.method ?? "GET";
    calls.push({ url, method });
    if (method === "POST")
      return json(
        {
          id: "n",
          name: "Laptop",
          hint: "mrd_abcd",
          created_at: "",
          last_used_at: null,
          token: "mrd_secret",
        },
        201,
      );
    if (method === "DELETE") return new Response(null, { status: 204 });
    return json(list);
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TokensSection />
    </QueryClientProvider>,
  );
  return calls;
}

afterEach(() => vi.restoreAllMocks());

describe("TokensSection", () => {
  it("explains how to turn the endpoint on", async () => {
    renderSection({ enabled: false, url: URL, tokens: [] });
    expect(await screen.findByText("EXTERNAL_MCP_ENABLED=true")).toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("shows a new token once, with the Claude Code command", async () => {
    renderSection({ enabled: true, url: URL, tokens: [] });
    const form = await screen.findByRole("form", { name: "Create an access token" });
    await userEvent.type(within(form).getByLabelText("New token for"), "Laptop");
    await userEvent.click(within(form).getByRole("button", { name: "Create token" }));
    expect(await screen.findByText(/won't be shown again/)).toBeInTheDocument();
    expect(screen.getByText("mrd_secret")).toBeInTheDocument();
    expect(screen.getByText(claudeCodeCommand(URL, "mrd_secret"))).toBeInTheDocument();
  });

  it("lists tokens by name and hint and revokes them", async () => {
    const calls = renderSection({
      enabled: true,
      url: URL,
      tokens: [{ id: "t1", name: "Desktop", hint: "mrd_wxyz", created_at: "", last_used_at: null }],
    });
    const list = await screen.findByRole("list", { name: "Access tokens" });
    expect(within(list).getByText("Never used")).toBeInTheDocument();
    await userEvent.click(within(list).getByRole("button", { name: "Revoke Desktop" }));
    expect(calls).toContainEqual({ url: "/api/tokens/t1", method: "DELETE" });
  });

  it("builds the Claude Code command", () => {
    expect(claudeCodeCommand(URL, "mrd_x")).toBe(
      `claude mcp add --transport http meridian ${URL} --header "Authorization: Bearer mrd_x"`,
    );
  });
});
