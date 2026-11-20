import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ActivityPage } from "./activity-page";
import type { ActionEntry } from "./types";

const entry: ActionEntry = {
  id: "a1",
  proposal_id: null,
  conversation_id: null,
  server: "tasks",
  tool: "create_task",
  title: "Google Tasks: create task",
  outcome: "succeeded",
  detail: {},
  approved: false,
  created_at: "2027-01-10T09:00:00Z",
  undoable: true,
};

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

afterEach(() => vi.restoreAllMocks());

describe("ActivityPage", () => {
  it("undoes an automatic change", async () => {
    let undone = false;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/activity/a1/undo") {
        undone = true;
        return json({ ...entry, undoable: false });
      }
      return json(undone ? [{ ...entry, undoable: false }] : [entry]);
    });
    const router = createRouter({
      routeTree: createRootRoute({ component: ActivityPage }),
      history: createMemoryHistory(),
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Automatic")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    await vi.waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.some(([u]) => String(u) === "/api/activity/a1/undo")).toBe(true);
  });
});
