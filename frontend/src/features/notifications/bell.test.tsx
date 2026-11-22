import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NotificationList } from "./api";
import { NotificationBell } from "./bell";

const list: NotificationList = {
  unread: 1,
  items: [
    {
      id: "n1",
      kind: "reply",
      title: "Priya Raman picked Tue 15 Dec, 14:00",
      body: "Re: Time for a sync?. The booking is ready for your approval.",
      link: "/approvals",
      read_at: null,
      created_at: new Date().toISOString(),
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

describe("NotificationBell", () => {
  it("shows unread replies and opens them", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => new Response(JSON.stringify(list), { status: 200 }));
    const router = createRouter({
      routeTree: createRootRoute({ component: NotificationBell }),
      history: createMemoryHistory(),
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    const bell = await screen.findByRole("button", { name: "Notifications (1 unread)" });
    await userEvent.click(bell);
    await userEvent.click(await screen.findByText("Priya Raman picked Tue 15 Dec, 14:00"));
    expect(fetchMock.mock.calls.some(([u]) => String(u) === "/api/notifications/n1/read")).toBe(true);
  });
});
