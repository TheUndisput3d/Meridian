import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./client";

function setCookie(value: string) {
  // biome-ignore lint/suspicious/noDocumentCookie: tests seed the CSRF cookie the client reads
  document.cookie = value;
}

afterEach(() => {
  vi.restoreAllMocks();
  setCookie("meridian_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT");
});

function mockFetch(response: Response) {
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(response);
}

describe("api", () => {
  it("sends the CSRF cookie as a header on unsafe requests", async () => {
    setCookie("meridian_csrf=abc123");
    const fetchSpy = mockFetch(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await api("/api/thing", { json: { a: 1 } });
    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("x-csrf-token")).toBe("abc123");
  });

  it("does not send the CSRF header on GET", async () => {
    setCookie("meridian_csrf=abc123");
    const fetchSpy = mockFetch(new Response("{}", { status: 200 }));
    await api("/api/thing");
    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(new Headers(init.headers).has("x-csrf-token")).toBe(false);
  });

  it("raises ApiError with the problem title and detail", async () => {
    mockFetch(
      new Response(JSON.stringify({ title: "Wrong email or password", status: 401 }), {
        status: 401,
        headers: { "content-type": "application/problem+json" },
      }),
    );
    await expect(api("/api/auth/login", { json: {} })).rejects.toMatchObject({
      status: 401,
      title: "Wrong email or password",
    });
  });

  it("returns undefined for 204 responses", async () => {
    mockFetch(new Response(null, { status: 204 }));
    await expect(api("/api/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });

  it("is an Error subclass", () => {
    expect(new ApiError(500, "x")).toBeInstanceOf(Error);
  });
});
