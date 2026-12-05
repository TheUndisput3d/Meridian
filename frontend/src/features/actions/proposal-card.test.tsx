import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProposalCard } from "./proposal-card";
import type { Proposal } from "./types";

const HASH = "a".repeat(64);

const email: Proposal = {
  id: "p1",
  conversation_id: "c1",
  run_id: "r1",
  agent: "mail",
  server: "gmail",
  tool: "send_email",
  kind: "email",
  title: "Email to dana@acme.example: Running late",
  arguments: {
    to: ["dana@acme.example"],
    cc: null,
    subject: "Running late",
    body: "Ten minutes late. Alex",
    reply_to_thread_id: "",
  },
  arguments_hash: HASH,
  version: 1,
  context: {},
  untrusted_origin: false,
  origin_note: "",
  status: "pending",
  result: null,
  error: null,
  created_at: "2027-01-10T09:00:00Z",
  decided_at: null,
  executed_at: null,
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

function renderCard(proposal: Proposal, respond: (url: string, init?: RequestInit) => Response) {
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (input, init) => respond(String(input), init as RequestInit));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ProposalCard proposal={proposal} />
    </QueryClientProvider>,
  );
  return fetchMock;
}

afterEach(() => vi.restoreAllMocks());

describe("ProposalCard", () => {
  it("shows the exact email and approves that exact version", async () => {
    const fetchMock = renderCard(email, (url) =>
      url.endsWith("/approve")
        ? json({
            ...email,
            status: "succeeded",
            result: { status: "sent", gmail_link: "https://mail.google.com/x" },
          })
        : json(email),
    );
    const card = screen.getByRole("region", { name: /^Email to dana/ });
    expect(within(card).getByText("dana@acme.example")).toBeInTheDocument();
    expect(within(card).getByText("Ten minutes late. Alex")).toBeInTheDocument();
    expect(within(card).getByText("Needs your approval")).toBeInTheDocument();

    await userEvent.click(within(card).getByRole("button", { name: "Send" }));
    expect(await within(card).findByText("Sent")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Open in Gmail/ })).toHaveAttribute(
      "href",
      "https://mail.google.com/x",
    );

    const approve = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/approve"));
    expect(JSON.parse(String(approve?.[1]?.body))).toEqual({ version: 1, arguments_hash: HASH });
  });

  it("edits send only the changed fields", async () => {
    const fetchMock = renderCard(email, (_url, init) =>
      init?.method === "PATCH"
        ? json({ ...email, version: 2, arguments: { ...email.arguments, subject: "Late" } })
        : json(email),
    );
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    const subject = screen.getByLabelText("Subject");
    await userEvent.clear(subject);
    await userEvent.type(subject, "Late");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Late")).toBeInTheDocument();
    const patch = fetchMock.mock.calls.find(([, i]) => (i as RequestInit | undefined)?.method === "PATCH");
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ version: 1, changes: { subject: "Late" } });
  });

  it("warns when the action was suggested after reading someone else's content", () => {
    renderCard(
      { ...email, untrusted_origin: true, origin_note: "Prepared after reading content from: gmail." },
      () => json(email),
    );
    expect(screen.getByText(/check the recipients and wording/)).toBeInTheDocument();
  });

  it("shows the reviewer's notes, and says when they were about Meridian's draft", () => {
    const review = [
      {
        level: "warn" as const,
        text: "x@evil.example only appeared in content from gmail.",
        by: "check" as const,
      },
      { level: "info" as const, text: "The list has no links.", by: "reviewer" as const },
    ];
    renderCard({ ...email, review }, () => json(email));
    const notes = screen.getByRole("region", { name: "Reviewer notes" });
    expect(notes).toHaveTextContent("Reviewer notes");
    expect(notes).toHaveTextContent("x@evil.example only appeared");
    expect(notes).toHaveTextContent("The list has no links. (reviewer model)");
    cleanup();
    renderCard({ ...email, review, version: 2 }, () => json(email));
    expect(screen.getByText("Reviewer notes on Meridian's draft")).toBeInTheDocument();
  });

  it("shows no notes section when the reviewer found nothing", () => {
    renderCard({ ...email, review: [] }, () => json(email));
    expect(screen.queryByRole("region", { name: "Reviewer notes" })).not.toBeInTheDocument();
  });

  it("shows a rescheduled event as before and after", () => {
    const update: Proposal = {
      ...email,
      server: "calendar",
      tool: "update_event",
      kind: "event_update",
      title: "Move event",
      arguments: { event_id: "e01", start: "2027-01-12T15:00", end: "2027-01-12T15:30", notify_guests: true },
      context: {
        event: { events: [{ title: "Design review", start: "2027-01-11T15:00", end: "2027-01-11T15:30" }] },
      },
    };
    renderCard(update, () => json(update));
    expect(screen.getByText("Design review")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Update" })).toBeInTheDocument();
    expect(screen.getByText("Will be notified")).toBeInTheDocument();
  });
});

describe("booking card", () => {
  it("switches to another found slot by editing the proposal", async () => {
    const event: Proposal = {
      ...email,
      server: "calendar",
      tool: "create_event",
      kind: "event",
      title: "New event: Sync",
      arguments: {
        title: "Sync",
        start: "2027-01-11T09:00",
        end: "2027-01-11T09:30",
        attendees: [],
        add_meet: true,
      },
      context: {
        slots: [
          { start: "2027-01-11T09:00:00Z", end: "2027-01-11T09:30:00Z" },
          { start: "2027-01-12T09:00:00Z", end: "2027-01-12T09:30:00Z" },
        ],
      },
    };
    const fetchMock = renderCard(event, (_url, init) =>
      init?.method === "PATCH"
        ? json({
            ...event,
            version: 2,
            arguments: { ...event.arguments, start: "2027-01-12T09:00", end: "2027-01-12T09:30" },
          })
        : json(event),
    );
    const chips = screen.getAllByRole("button", { pressed: false });
    await userEvent.click(chips[0] as HTMLElement);
    const patch = fetchMock.mock.calls.find(([, i]) => (i as RequestInit | undefined)?.method === "PATCH");
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({
      version: 1,
      changes: { start: "2027-01-12T09:00", end: "2027-01-12T09:30" },
    });
    expect(await screen.findByRole("button", { pressed: true, name: /12 Jan|Jan 12/ })).toBeInTheDocument();
  });
});
