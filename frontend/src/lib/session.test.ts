import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isProtectedPath, safeNextPath } from "@/lib/auth";

const reply = (status: number, body: unknown) =>
  new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
const session = (id: number, csrf: string) =>
  reply(200, { user: { id, email: `u${id}@example.test` }, csrf_token: csrf });
const failure = (status: number, code: string) =>
  reply(status, { detail: { code, message: code } });

let api: typeof import("@/lib/api");
let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(async () => {
  vi.resetModules();
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  api = await import("@/lib/api");
});
afterEach(() => vi.unstubAllGlobals());

const csrfOf = (call: number) =>
  (fetchMock.mock.calls[call][1].headers as Headers).get("X-CSRF-Token");

describe("session client", () => {
  it("sends the cookie always and the CSRF token only on unsafe requests", async () => {
    fetchMock
      .mockResolvedValueOnce(session(1, "t1"))
      .mockResolvedValueOnce(reply(200, []))
      .mockResolvedValueOnce(reply(204, null));
    await api.login("u1@example.test", "pw");
    await api.listDocuments();
    await api.deleteDocument(5);
    expect(fetchMock.mock.calls.every((c) => c[1].credentials === "include")).toBe(true);
    expect(csrfOf(1)).toBeNull();
    expect(csrfOf(2)).toBe("t1");
  });

  it("reports a lost session, but not a wrong password", async () => {
    const listener = vi.fn();
    api.onSessionChange(listener);
    fetchMock.mockResolvedValueOnce(failure(401, "invalid_credentials"));
    await expect(api.login("a@example.test", "bad")).rejects.toMatchObject({
      status: 401,
      code: "invalid_credentials",
    });
    expect(listener).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(failure(401, "session_required"));
    await expect(api.listDocuments()).rejects.toMatchObject({ status: 401 });
    expect(listener.mock.calls).toEqual([[null]]);
  });

  it("refreshes a stale CSRF token once for the same user", async () => {
    fetchMock
      .mockResolvedValueOnce(session(1, "old"))
      .mockResolvedValueOnce(failure(403, "csrf_invalid"))
      .mockResolvedValueOnce(session(1, "new"))
      .mockResolvedValueOnce(reply(204, null));
    await api.fetchSession();
    await api.deleteDocument(5);
    expect(csrfOf(3)).toBe("new");
  });

  it("gives up after one refresh", async () => {
    fetchMock
      .mockResolvedValueOnce(failure(403, "csrf_invalid"))
      .mockResolvedValueOnce(session(1, "new"))
      .mockResolvedValueOnce(failure(403, "csrf_invalid"));
    await expect(api.deleteDocument(5)).rejects.toMatchObject({ status: 403 });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("never repeats an action as a different user", async () => {
    const listener = vi.fn();
    api.onSessionChange(listener);
    fetchMock
      .mockResolvedValueOnce(session(1, "a"))
      .mockResolvedValueOnce(failure(403, "csrf_invalid"))
      .mockResolvedValueOnce(session(2, "b"));
    await api.fetchSession();
    await expect(api.deleteDocument(5)).rejects.toMatchObject({ status: 403 });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(listener).toHaveBeenCalledWith({ id: 2, email: "u2@example.test" });
  });
});

describe("redirects", () => {
  it("protects document pages only", () => {
    expect(["/documents", "/documents/4", "/analyze", "/dashboard", "/search", "/ask"].every(isProtectedPath)).toBe(true);
    expect(["/", "/login", "/faq", "/documentsx"].some(isProtectedPath)).toBe(false);
  });

  it.each([
    ["/documents/4?x=1#top", "/documents/4?x=1#top"],
    [null, "/dashboard"],
    ["https://evil.example", "/dashboard"],
    ["//evil.example/documents", "/dashboard"],
    ["/\\evil.example/documents", "/dashboard"],
    ["/\t/evil.example/documents", "/dashboard"],
    ["/.//evil.example", "/dashboard"],
    ["javascript:alert(1)", "/dashboard"],
    ["/login?next=/login", "/dashboard"],
  ])("maps %j to %s", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });
});
