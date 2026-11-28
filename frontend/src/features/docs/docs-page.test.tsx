import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail, DocumentInfo, SearchHit } from "./api";
import { DocsPage, Highlighted } from "./docs-page";

const lease: DocumentInfo = {
  id: "d1",
  title: "Lease",
  filename: "Lease.pdf",
  media_type: "application/pdf",
  size_bytes: 52_000,
  status: "ready",
  error: null,
  pages: 3,
  chunk_count: 8,
  created_at: "2026-12-10T09:00:00Z",
  indexed_at: "2026-12-10T09:00:05Z",
};
const detail: DocumentDetail = {
  ...lease,
  passages: [{ id: "c1", ordinal: 0, page: 2, text: "Notice period: one month." }],
};
const hits: SearchHit[] = [
  {
    passage_id: "c1",
    document_id: "d1",
    title: "Lease",
    page: 2,
    text: "Notice period: one month.",
    score: 1,
  },
];
const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

afterEach(() => vi.restoreAllMocks());

function renderPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DocsPage />
    </QueryClientProvider>,
  );
}

describe("DocsPage", () => {
  it("opens a document's passages and searches with page links", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith("/api/documents/search")) return json(hits);
      if (url === "/api/documents/d1") return json(detail);
      return json([lease]);
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Lease/ }));
    const passages = await screen.findByRole("list", { name: "Passages" });
    expect(within(passages).getByText("p. 2")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Search documents"), "notice");
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getByRole("link", { name: /Open/ })).toHaveAttribute(
      "href",
      "/api/documents/d1/file#page=2",
    );
    expect(within(results).getByText("Notice", { selector: "mark" })).toBeInTheDocument();
  });

  it("uploads a file", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (_input, init) =>
        init?.method === "POST" ? json({ ...lease, status: "processing", duplicate: false }) : json([]),
      );
    renderPage();
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
    const file = new File(["# Notes"], "notes.md", { type: "text/markdown" });
    const input = document.querySelector<HTMLInputElement>('input[type="file"]');
    if (!input) throw new Error("no file input");
    await userEvent.upload(input, file);
    await vi.waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = fetchMock.mock.calls.find(([, i]) => i?.method === "POST");
    const body = post?.[1]?.body;
    expect(body instanceof FormData ? body.get("file") : null).toBeInstanceOf(File);
  });
});

describe("Highlighted", () => {
  it("marks whole words that start with a query word and skips stopwords", () => {
    const { container } = render(
      <Highlighted
        text="Either party may end the tenancy, ending on the last day."
        query="how to end the tenancy"
      />,
    );
    const marks = [...container.querySelectorAll("mark")].map((m) => m.textContent);
    expect(marks).toEqual(["end", "tenancy", "ending"]);
    expect(container.textContent).toBe("Either party may end the tenancy, ending on the last day.");
  });
});
