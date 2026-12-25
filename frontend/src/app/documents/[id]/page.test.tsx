// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import type { DocumentMetadata } from "@/types/documents";
import type { Question } from "@/types/questions";
import DocumentDetailPage from "./page";

const nav = vi.hoisted(() => ({ search: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ id: "7" }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
vi.mock("../../../../components/Navbar", () => ({ default: () => null }));
vi.mock("@/components/DocumentAnalysisPanel", () => ({ default: () => null }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof api>()),
  getDocument: vi.fn(),
  askQuestion: vi.fn(),
  getQuestion: vi.fn(),
  listQuestions: vi.fn(),
}));

const doc = (raw_text: string | null) =>
  ({ id: 7, filename: "roads.pdf", status: "ready", raw_text }) as DocumentMetadata;
const citation = (char_start: number, char_end: number, quote: string) => ({
  document_id: 7, filename: "roads.pdf", page: 2, char_start, char_end, quote,
});
const answer = {
  id: 3,
  text: "When is it due?",
  status: "answered",
  answer: {
    statements: [{ text: "In October.", citations: [citation(0, 7, "Reports"), citation(12, 15, "due")] }],
    dropped_statements: 0,
  },
  error_message: null,
  model_name: "test-model",
  created_at: "2026-12-25T10:00:00Z",
  completed_at: "2026-12-25T10:01:00Z",
} as Question;

const scrolled = vi.fn();
beforeEach(() => {
  nav.search = "";
  Element.prototype.scrollIntoView = function () {
    scrolled(this.textContent);
  };
  vi.mocked(api.getDocument).mockResolvedValue(doc("Reports are due in October."));
  vi.mocked(api.listQuestions).mockResolvedValue([]);
  vi.mocked(api.askQuestion).mockResolvedValue(answer);
  vi.mocked(api.getQuestion).mockResolvedValue(answer);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("asks about this document and keeps the answer while showing each quotation", async () => {
  const view = render(<DocumentDetailPage />);
  const input = (await screen.findByLabelText("Your question")) as HTMLInputElement;
  await waitFor(() => expect(api.listQuestions).toHaveBeenCalledWith(7));
  fireEvent.change(input, { target: { value: "When is it due?" } });
  fireEvent.submit(input.form as HTMLFormElement);
  await screen.findByText("In October.");
  expect(api.askQuestion).toHaveBeenCalledWith("When is it due?", 7);

  const links = screen.getAllByRole("link", { name: "Show in text, page 2" });
  for (const [index, quote] of ["Reports", "due"].entries()) {
    nav.search = new URL(links[index].getAttribute("href")!, "http://x").search;
    act(() => view.rerender(<DocumentDetailPage />));
    expect(scrolled).toHaveBeenLastCalledWith(quote);
    expect(screen.getByText("In October.")).toBeTruthy();
  }
});

it("offers no questions for a document without text", async () => {
  vi.mocked(api.getDocument).mockResolvedValue(doc(null));
  render(<DocumentDetailPage />);
  await screen.findByText(/No extracted text/);
  expect(screen.queryByLabelText("Your question")).toBeNull();
});
