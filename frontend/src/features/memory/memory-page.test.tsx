import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Memory } from "./api";
import { MemoryPage } from "./memory-page";

const memory: Memory = {
  profile: {
    name: "Alex",
    timezone: "Europe/London",
    working_start: "09:00",
    working_end: "17:30",
    meeting_minutes: 30,
    signature: "",
  },
  people: [{ id: "p1", alias: "my landlord", name: "Tom Hale", email: "tom@lettings.example" }],
  facts: [{ id: "f1", text: "Is vegetarian.", source: "agent" }],
};

const json = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

afterEach(() => vi.restoreAllMocks());

function renderPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryPage />
    </QueryClientProvider>,
  );
}

describe("MemoryPage", () => {
  it("saves only the changed profile fields", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "PATCH") return json({ ...memory.profile, signature: "Alex M." });
      return json(memory);
    });
    renderPage();
    const save = await screen.findByRole("button", { name: /Save profile/ });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Email signature"), "Alex M.");
    await userEvent.click(save);
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "PATCH")).toBe(true));
    const patch = fetchMock.mock.calls.find(([, i]) => i?.method === "PATCH");
    expect(String(patch?.[0])).toBe("/api/memory/profile");
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ signature: "Alex M." });
  });

  it("shows who saved a fact and forgets it", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (_input, init) =>
        init?.method === "DELETE" ? json(null, 204) : json(memory),
      );
    renderPage();
    const facts = await screen.findByRole("region", { name: "Facts and preferences" });
    expect(within(facts).getByText("Agent")).toBeInTheDocument();
    expect(screen.getByText("“my landlord”")).toBeInTheDocument();
    await userEvent.click(within(facts).getByRole("button", { name: "Forget: Is vegetarian." }));
    await vi.waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([u, i]) => String(u) === "/api/memory/facts/f1" && i?.method === "DELETE"),
      ).toBe(true),
    );
  });
});
