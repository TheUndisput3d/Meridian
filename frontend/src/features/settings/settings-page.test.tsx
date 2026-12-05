import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { GoogleStatus } from "@/features/google/types";
import { SettingsPage } from "./settings-page";

const toastError = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({ toast: { error: toastError, success: vi.fn() } }));

const ALL_SCOPES = [
  "openid",
  "https://www.googleapis.com/auth/userinfo.email",
  "https://www.googleapis.com/auth/gmail.modify",
  "https://www.googleapis.com/auth/calendar.events",
  "https://www.googleapis.com/auth/calendar.readonly",
  "https://www.googleapis.com/auth/contacts.readonly",
  "https://www.googleapis.com/auth/contacts.other.readonly",
  "https://www.googleapis.com/auth/tasks",
];

const base: GoogleStatus = {
  mode: "real",
  configured: true,
  connected: false,
  needs_reconnect: false,
  scopes: [],
  missing_scopes: [],
  redirect_uri: "http://localhost:8080/api/google/callback",
};

const ZERO = { spent_usd: "0", cap_usd: "2.00" };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function renderSettings(status: Partial<GoogleStatus>, extra: Record<string, () => Response> = {}) {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    if (url === "/api/google/status") return json({ ...base, ...status });
    if (url === "/api/integrations" && !extra[url]) return json([]);
    if (url === "/api/tokens" && !extra[url]) return json({ enabled: false, url: "", tokens: [] });
    if (url === "/api/models" && !extra[url]) return json({ models: [], modes: [] });
    if (url === "/api/usage" && !extra[url])
      return json({ today: ZERO, month: ZERO, per_run_cap_usd: "0.50", days: [], models: [] });
    const handler = extra[url];
    if (!handler) throw new Error(`Unexpected request to ${url}`);
    return handler();
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
  return fetchMock;
}

afterEach(() => vi.restoreAllMocks());

describe("SettingsPage → Google", () => {
  it("explains how to configure OAuth, with the exact redirect URI", async () => {
    renderSettings({ configured: false });
    expect(await screen.findByText("Set up a Google OAuth client first")).toBeInTheDocument();
    expect(screen.getByText(base.redirect_uri)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /connect google/i })).not.toBeInTheDocument();
  });

  it("starts the OAuth flow when Connect is clicked", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const fetchMock = renderSettings(
      {},
      {
        "/api/google/connect": () =>
          json({ authorization_url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" }),
      },
    );
    await userEvent.click(await screen.findByRole("button", { name: /connect google/i }));
    await vi.waitFor(() =>
      expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?x=1"),
    );
    const [, init] = fetchMock.mock.calls.find(([url]) => url === "/api/google/connect") ?? [];
    expect(init?.method).toBe("POST");
    vi.unstubAllGlobals();
  });

  it("says why Connect Google failed instead of doing nothing", async () => {
    renderSettings(
      {},
      {
        "/api/google/connect": () => json({ title: "CSRF token missing or invalid", status: 403 }, 403),
      },
    );
    await userEvent.click(await screen.findByRole("button", { name: /connect google/i }));
    await vi.waitFor(() =>
      expect(toastError).toHaveBeenCalledWith(
        "Could not start Google sign-in: CSRF token missing or invalid",
        {
          description: "Sign out and back in, then try again.",
        },
      ),
    );
  });

  it("shows the account, granted permissions and a missing one", async () => {
    renderSettings({
      connected: true,
      email: "alex@gmail.example",
      scopes: ALL_SCOPES.filter((s) => !s.endsWith("/tasks")),
      missing_scopes: ["https://www.googleapis.com/auth/tasks"],
      needs_reconnect: true,
    });
    expect(await screen.findByText("alex@gmail.example")).toBeInTheDocument();
    expect(screen.getByText("Reconnect needed")).toBeInTheDocument();
    expect(screen.getByText(/Manage Google Tasks/)).toHaveTextContent("not granted");
    expect(screen.getByRole("button", { name: /reconnect/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect" })).toBeInTheDocument();
  });

  it("says when it is running on demo data", async () => {
    renderSettings({ mode: "demo", connected: true, email: "alex@example.com (demo)" });
    expect(await screen.findByText("Demo data")).toBeInTheDocument();
    const google = screen.getByRole("region", { name: /google/i });
    expect(within(google).queryByRole("button", { name: /connect/i })).not.toBeInTheDocument();
  });
});
