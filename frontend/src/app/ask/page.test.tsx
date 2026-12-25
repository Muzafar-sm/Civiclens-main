// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useSyncExternalStore } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AuthProvider from "@/components/AuthProvider";
import AskPage from "./page";

const nav = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  const state = {
    url: "/ask",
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
const App = () => (useUrl().pathname === "/ask" ? <AskPage /> : null);

const question = (id: number, extra = {}) => ({
  id,
  text: `Question ${id}?`,
  status: "queued",
  answer: null,
  error_message: null,
  model_name: null,
  created_at: "2026-12-24T10:00:00Z",
  completed_at: null,
  ...extra,
});
const answered = (id: number, dropped = 0) =>
  question(id, {
    status: "answered",
    model_name: "test-model",
    answer: {
      statements: [
        {
          text: "Reports are due by 31 October.",
          citations: [
            { document_id: 7, filename: "roads.pdf", page: 2, char_start: 5, char_end: 40, quote: "by 31 October <b>2025</b>" },
          ],
        },
      ],
      dropped_statements: dropped,
    },
  });

type Handler = (body?: string) => { status: number; body?: unknown };
let routes: Record<string, Handler>;
let calls: string[];

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  calls = [];
  routes = { "GET /api/questions": () => ({ status: 200, body: [] }) };
  vi.stubGlobal("confirm", () => true);
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname;
    if (path === "/api/auth/session") {
      return Response.json({ user: { id: 1, email: "a@example.test" }, csrf_token: "c" });
    }
    const key = `${init.method} ${path}`;
    calls.push(key);
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected ${key}`);
    const { status, body } = handler(init.body as string);
    return status === 204 ? new Response(null, { status }) : Response.json(body, { status });
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const count = (key: string) => calls.filter((call) => call === key).length;

async function open(url = "/ask") {
  act(() => nav.go(url));
  render(
    <AuthProvider>
      <App />
    </AuthProvider>
  );
  return (await screen.findByLabelText("Your question")) as HTMLInputElement;
}

describe("ask page", () => {
  it("asks once, waits for the answer and links each quotation to its place", async () => {
    let polls = 0;
    routes["POST /api/questions"] = (body) => {
      expect(JSON.parse(String(body))).toEqual({ question: "When is it due?" });
      return { status: 202, body: question(3) };
    };
    routes["GET /api/questions/3"] = () => ({
      status: 200,
      body: ++polls < 3 ? question(3, { status: "processing" }) : answered(3),
    });
    const input = await open();
    expect(screen.getByText(/are sent to Google Gemini/)).toBeTruthy();
    fireEvent.change(input, { target: { value: " When is it due? " } });
    fireEvent.submit(input.form as HTMLFormElement);
    fireEvent.submit(input.form as HTMLFormElement); // double click
    await screen.findByText(/checking the answer/);
    expect(nav.url).toBe("/ask?id=3");
    await act(() => vi.advanceTimersByTimeAsync(5000));
    const link = await screen.findByRole("link", { name: "roads.pdf, page 2" });
    expect(link.getAttribute("href")).toBe("/documents/7?from=5&to=40");
    expect(screen.getByText(/by 31 October <b>2025<\/b>/)).toBeTruthy(); // text, not HTML
    expect(screen.getByText(/Written by AI \(test-model\)/)).toBeTruthy();
    expect(count("POST /api/questions")).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(polls).toBe(3); // stops when the answer is final
  });

  it.each(["", "  ", "ab"])("rejects %j without a request", async (value) => {
    const input = await open();
    fireEvent.change(input, { target: { value } });
    fireEvent.submit(input.form as HTMLFormElement);
    expect(screen.getByRole("alert").textContent).toBe("Enter a question.");
    expect(document.activeElement).toBe(input);
    expect(count("POST /api/questions")).toBe(0);
  });

  it("says when documents hold no answer and when statements were removed", async () => {
    routes["GET /api/questions/4"] = () => ({
      status: 200,
      body: question(4, { status: "insufficient" }),
    });
    routes["GET /api/questions/5"] = () => ({ status: 200, body: answered(5, 2) });
    await open("/ask?id=4");
    await screen.findByText(/do not contain enough information/);
    expect(screen.queryByText(/Written by AI/)).toBeNull();
    act(() => nav.go("/ask?id=5"));
    await screen.findByText(/2 statements were removed/);
    expect(screen.queryByText(/do not contain enough/)).toBeNull();
  });

  it("shows failures, the daily limit and a missing question", async () => {
    routes["GET /api/questions/6"] = () => ({
      status: 200,
      body: question(6, { status: "failed", error_message: "The AI service took too long to answer." }),
    });
    routes["GET /api/questions/9"] = () => ({ status: 404, body: { detail: "Question not found" } });
    routes["POST /api/questions"] = () => ({
      status: 429,
      body: { detail: { code: "question_quota_exceeded", message: "You have reached the limit." } },
    });
    const input = await open("/ask?id=6");
    await screen.findByText("The AI service took too long to answer.");
    fireEvent.change(input, { target: { value: "Another?" } });
    fireEvent.submit(input.form as HTMLFormElement);
    await screen.findByText("You have reached the limit.");
    expect(input.value).toBe("Another?"); // nothing typed is lost
    act(() => nav.go("/ask?id=9"));
    await screen.findByText("Question not found");
    await act(() => vi.advanceTimersByTimeAsync(10000));
    expect(count("GET /api/questions/9")).toBe(1);
  });

  it("keeps waiting through a short outage", async () => {
    let up = false;
    routes["GET /api/questions/8"] = () => {
      if (!up) throw new TypeError("Failed to fetch");
      return { status: 200, body: answered(8) };
    };
    await open("/ask?id=8");
    await screen.findByText(/server cannot be reached/);
    up = true;
    await act(() => vi.advanceTimersByTimeAsync(2500));
    await screen.findByText("Reports are due by 31 October.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("lists recent questions and deletes one", async () => {
    let rows = [answered(2), answered(1)];
    routes["GET /api/questions"] = () => ({ status: 200, body: rows });
    routes["GET /api/questions/2"] = () => ({ status: 200, body: answered(2) });
    routes["DELETE /api/questions/2"] = () => {
      rows = rows.slice(1);
      return { status: 204 };
    };
    await open("/ask?id=2");
    fireEvent.click(await screen.findByRole("button", { name: "Delete question: Question 2?" }));
    await waitFor(() => expect(nav.url).toBe("/ask"));
    await waitFor(() => expect(screen.queryByText("Question 2?")).toBeNull());
    expect(screen.getByRole("button", { name: "Question 1?" })).toBeTruthy();
  });

  it("returns to the same question after the session has ended", async () => {
    routes["GET /api/questions/2"] = () => ({
      status: 401,
      body: { detail: { code: "session_required", message: "x" } },
    });
    act(() => nav.go("/ask?id=2"));
    render(<AuthProvider><App /></AuthProvider>);
    await waitFor(() => expect(nav.url).toBe("/login?next=%2Fask%3Fid%3D2"));
  });
});
