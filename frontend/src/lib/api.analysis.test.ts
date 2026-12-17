import { afterEach, describe, expect, it, vi } from "vitest";
import {
  analyzeDocument,
  getDocumentInsight,
  getLatestDocumentInsight,
  listDocumentInsights,
} from "@/lib/api";
import { ApiError } from "@/types/documents";

const completedInsight = {
  id: 7,
  document_id: 3,
  analysis_status: "completed",
  provider: "openai",
  model_name: "gpt-4o-mini",
  prompt_version: "document-analysis-v1",
  input_hash: "b".repeat(64),
  generated_at: "2026-12-10T12:00:00",
  completed_at: "2026-12-10T12:01:00",
  error_message: null,
  summary: "Council approved the measure.",
  result_json: {
    executive_summary: "Council approved the measure.",
    key_findings: [
      {
        title: "Approval",
        description: "The council approved it.",
        supporting_evidence: "approved the measure",
      },
    ],
    entities: [],
    important_dates_and_figures: [],
    topics: ["policy"],
  },
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("analysis API client", () => {
  it("posts analyze and returns insight detail", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 201,
      json: async () => completedInsight,
      headers: { get: () => "application/json" },
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await analyzeDocument(3);
    expect(result.id).toBe(7);
    expect(result.analysis_status).toBe("completed");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/documents/3/analyze",
      expect.objectContaining({ method: "POST" })
    );
  });

  it("loads history", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          document_id: 3,
          items: [
            {
              id: 7,
              document_id: 3,
              analysis_status: "completed",
              provider: "openai",
              model_name: "gpt-4o-mini",
              prompt_version: "document-analysis-v1",
              input_hash: null,
              generated_at: "2026-12-10T12:00:00",
              completed_at: "2026-12-10T12:01:00",
              error_message: null,
              summary: "Council approved the measure.",
            },
          ],
        }),
        headers: { get: () => "application/json" },
      })
    );

    const history = await listDocumentInsights(3);
    expect(history.document_id).toBe(3);
    expect(history.items).toHaveLength(1);
  });

  it("returns null for latest when backend responds 404", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({
          detail: "No successful analysis found for this document",
        }),
        headers: { get: () => "application/json" },
      })
    );

    await expect(getLatestDocumentInsight(3)).resolves.toBeNull();
  });

  it("loads an individual insight", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => completedInsight,
        headers: { get: () => "application/json" },
      })
    );

    const detail = await getDocumentInsight(3, 7);
    expect(detail.result_json?.executive_summary).toContain("Council");
  });

  it("surfaces backend error responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        json: async () => ({
          detail: {
            message: "OPENAI_API_KEY is not configured.",
            insight_id: 11,
            analysis_status: "failed",
          },
        }),
        headers: { get: () => "application/json" },
      })
    );

    await expect(analyzeDocument(3)).rejects.toMatchObject({
      name: "ApiError",
      status: 503,
      message: "OPENAI_API_KEY is not configured.",
    });
  });

  it("propagates network interruptions", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new TypeError("Failed to fetch"))
    );

    await expect(analyzeDocument(3)).rejects.toBeInstanceOf(TypeError);
  });

  it("maps conflict when analysis is already processing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 409,
        json: async () => ({
          detail: {
            message: "Analysis already in progress for this document (insight_id=5).",
            insight_id: 5,
          },
        }),
        headers: { get: () => "application/json" },
      })
    );

    try {
      await analyzeDocument(3);
      expect.fail("expected ApiError");
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError);
      expect((err as ApiError).status).toBe(409);
      expect((err as ApiError).message).toMatch(/already in progress/i);
    }
  });
});
