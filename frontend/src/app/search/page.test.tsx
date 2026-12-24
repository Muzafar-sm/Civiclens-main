// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useSyncExternalStore } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AuthProvider from "@/components/AuthProvider";
import SearchPage from "./page";

// A minimal router: the address bar is the only state, as in the application.
const nav = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  const state = {
    url: "/search",
    go(url: string) {
      state.url = url;
      window.history.replaceState(null, "", url);
      listeners.forEach((listener) => listener());
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  return state;
});
const router = { push: nav.go, replace: nav.go };
const useUrl = () => new URL(useSyncExternalStore(nav.subscribe, () => nav.url), "http://x");
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => useUrl().pathname,
  useSearchParams: () => useUrl().searchParams,
}));

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
const passage = (id: number, extra = {}) => ({
  chunk_id: id,
  document_id: 40 + id,
  filename: `minutes-${id}.pdf`,
  page: 3,
  heading: "Section 2 Deadline",
  char_start: 10,
  char_end: 90,
  text: "Contractors must submit monthly reports about the policies.",
  score: 0.1,
  ...extra,
});

let answers: (() => Response | Promise<Response>)[];
let searches: { url: string; init: RequestInit }[];

beforeEach(() => {
  nav.url = "/search";
  answers = [];
  searches = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (url.endsWith("/api/auth/session")) {
      return json(200, { user: { id: 1, email: "a@example.test" }, csrf_token: "csrf-1" });
    }
    searches.push({ url, init });
    const answer = answers.shift();
    if (!answer) throw new Error(`unexpected request to ${url}`);
    return answer();
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const found = (passages: unknown[], match = "all", notices: string[] = []) => () =>
  json(200, { match, notices, passages });

// Like the application: the search page exists only at its own address.
const App = () => (useUrl().pathname === "/search" ? <SearchPage /> : null);

async function open(url = "/search") {
  act(() => nav.go(url));
  render(
    <AuthProvider>
      <App />
    </AuthProvider>
  );
  return (await screen.findByLabelText(/words, a phrase/i)) as HTMLInputElement;
}

function submit(input: HTMLInputElement, value: string) {
  fireEvent.change(input, { target: { value } });
  // Enter in a text field and the Search button both submit the form.
  fireEvent.submit(input.form as HTMLFormElement);
}

describe("search page", () => {
  it("explains itself and sends nothing at first or while typing", async () => {
    const input = await open();
    expect(screen.getByRole("heading", { name: "Search documents" })).toBeTruthy();
    expect(screen.getByText(/All words must appear in the same passage/)).toBeTruthy();
    fireEvent.change(input, { target: { value: "roads" } });
    expect(searches).toHaveLength(0);
  });

  it("sends one request with the cookie and CSRF token, and keeps the query in the URL", async () => {
    answers = [found([passage(1)])];
    submit(await open(), "  monthly reports ");
    await screen.findByText("1 passage found.");
    expect(nav.url).toBe("/search?q=monthly%20reports");
    expect(searches).toHaveLength(1);
    const { url, init } = searches[0];
    expect(url).toBe("http://localhost:8000/api/search");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect((init.headers as Headers).get("X-CSRF-Token")).toBe("csrf-1");
    expect(JSON.parse(String(init.body))).toEqual({ query: "monthly reports", limit: 10 });
  });

  it.each(["", "   "])("rejects the empty query %j without a request", async (value) => {
    const input = await open();
    submit(input, value);
    expect(screen.getByRole("alert").textContent).toMatch(/at least one word/);
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(document.activeElement).toBe(input);
    expect(searches).toHaveLength(0);
  });

  it("shows file, location, passage, literal highlights and a link to the place", async () => {
    answers = [found([passage(1), passage(2, { page: null, heading: null })])];
    const input = await open("/search?q=monthly+policy");
    await screen.findByText("2 passages found.");
    expect(input.value).toBe("monthly policy");
    const [first, second] = screen.getAllByRole("listitem").filter((e) => e.querySelector("h2"));
    expect(first.textContent).toContain("minutes-1.pdf");
    expect(first.textContent).toContain("Page 3 · Begins under “Section 2 Deadline”");
    expect([...first.querySelectorAll("mark")].map((m) => m.textContent)).toEqual(["monthly"]);
    expect(first.querySelector("a")?.getAttribute("href")).toBe("/documents/41?from=10&to=90");
    expect(second.textContent).not.toMatch(/Page|Begins|null/); // nothing made up
  });

  it("shows text from documents as text, not as HTML", async () => {
    answers = [found([passage(1, { text: "<img src=x onerror=alert(1)> roads" })])];
    await open("/search?q=roads");
    await screen.findByText("1 passage found.");
    expect(document.querySelector("img")).toBeNull();
  });

  it("passes on the server's notices for loose matches and no results", async () => {
    answers = [
      found([passage(1)], "any", ["These contain some of them."]),
      found([], "none", ["No matching passage was found."]),
    ];
    const input = await open("/search?q=roads+zebra");
    await screen.findByText("These contain some of them.");
    submit(input, "zebra");
    await screen.findByText("No matching passage was found.");
    expect(screen.getByText(/Nothing to show for “zebra”/)).toBeTruthy();
    expect(screen.queryByText("minutes-1.pdf")).toBeNull();
  });

  it("says when only the best passages are shown", async () => {
    answers = [found(Array.from({ length: 10 }, (_, i) => passage(i)))];
    await open("/search?q=roads");
    await screen.findByText(/The 10 best passages/);
  });

  it("reports an error and tries again on request", async () => {
    answers = [
      () => json(500, { detail: "Search is unavailable." }),
      () => Promise.reject(new TypeError("Failed to fetch")),
      found([passage(1)]),
    ];
    await open("/search?q=roads");
    await screen.findByText("Search is unavailable.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText(/server cannot be reached/i);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("1 passage found.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("goes to sign-in and back to the same search when the session has ended", async () => {
    answers = [() => json(401, { detail: { code: "session_required", message: "x" } })];
    await open("/search?q=roads");
    await waitFor(() => expect(nav.url).toBe("/login?next=%2Fsearch%3Fq%3Droads"));
    expect(screen.queryByLabelText(/words, a phrase/i)).toBeNull();
  });

  it("does not repeat a search, and ignores an answer that arrives too late", async () => {
    let finishFirst = (_: Response) => {};
    answers = [
      () => new Promise((resolve) => (finishFirst = resolve)),
      found([passage(2)]),
    ];
    const input = await open("/search?q=old");
    expect(screen.getByRole("status").textContent).toMatch(/Searching/);
    submit(input, "old");
    submit(input, "old ");
    expect(searches).toHaveLength(1);
    submit(input, "new");
    await screen.findByText("minutes-2.pdf");
    await act(async () => finishFirst(found([passage(1)])()));
    expect(screen.queryByText("minutes-1.pdf")).toBeNull();
    expect(searches).toHaveLength(2);
  });

  it("clears the search and follows the browser's history", async () => {
    answers = [found([passage(1)]), found([passage(1)])];
    const input = await open("/search?q=roads");
    await screen.findByText("1 passage found.");
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect([nav.url, input.value]).toEqual(["/search", ""]);
    expect(document.activeElement).toBe(input);
    expect(screen.getByText(/All words must appear/)).toBeTruthy();
    act(() => nav.go("/search?q=roads")); // Back
    await screen.findByText("1 passage found.");
    expect(input.value).toBe("roads");
  });
});
