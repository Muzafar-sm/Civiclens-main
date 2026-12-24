import { describe, expect, it } from "vitest";
import {
  canAnalyseDocument,
  hasActiveProcessing,
  isActive,
  progressText,
  messageForAnalysisError,
  parseAnalysisResultPayload,
  whyCannotAnalyse,
} from "@/lib/analysis";
import { ApiError } from "@/types/documents";
import type { InsightHistoryItem } from "@/types/analysis";

function historyItem(
  overrides: Partial<InsightHistoryItem> = {}
): InsightHistoryItem {
  return {
    id: 1,
    document_id: 10,
    analysis_status: "completed",
    provider: "openai",
    model_name: "gpt-4o-mini",
    prompt_version: "document-analysis-v1",
    input_hash: "a".repeat(64),
    generated_at: "2026-12-10T10:00:00",
    completed_at: "2026-12-10T10:01:00",
    error_message: null,
    summary: "Summary",
    ...overrides,
  };
}

describe("canAnalyseDocument", () => {
  it("allows ready documents with text and no active processing", () => {
    expect(
      canAnalyseDocument({
        documentStatus: "ready",
        hasExtractedText: true,
        history: [],
        requestInFlight: false,
      })
    ).toBe(true);
  });

  it("blocks non-ready documents", () => {
    expect(
      canAnalyseDocument({
        documentStatus: "needs_ocr",
        hasExtractedText: false,
        history: [],
        requestInFlight: false,
      })
    ).toBe(false);
  });

  it("blocks when a processing history row exists", () => {
    expect(
      canAnalyseDocument({
        documentStatus: "ready",
        hasExtractedText: true,
        history: [historyItem({ analysis_status: "processing", completed_at: null })],
        requestInFlight: false,
      })
    ).toBe(false);
  });

  it("allows re-analysis after completed or failed attempts", () => {
    expect(
      canAnalyseDocument({
        documentStatus: "ready",
        hasExtractedText: true,
        history: [
          historyItem({ id: 2, analysis_status: "failed", error_message: "boom" }),
          historyItem({ id: 1, analysis_status: "completed" }),
        ],
        requestInFlight: false,
      })
    ).toBe(true);
  });
});

describe("hasActiveProcessing / whyCannotAnalyse", () => {
  it("treats in-flight request as processing", () => {
    expect(hasActiveProcessing([], true)).toBe(true);
    expect(
      whyCannotAnalyse({
        documentStatus: "ready",
        hasExtractedText: true,
        history: [],
        requestInFlight: true,
      })
    ).toMatch(/already in progress/i);
  });
});

describe("parseAnalysisResultPayload", () => {
  it("parses a completed result payload", () => {
    const parsed = parseAnalysisResultPayload({
      executive_summary: "Summary text.",
      key_findings: [
        {
          title: "Finding",
          description: "Desc",
          supporting_evidence: "quote",
          source_location: null,
          confidence: 0.8,
        },
      ],
      entities: [{ name: "Council", entity_type: "organization" }],
      important_dates_and_figures: [
        {
          value: "2026",
          label: "Year",
          context: "Budget year",
          source_evidence: "budget 2026",
        },
      ],
      topics: ["budget"],
    });
    expect(parsed?.executive_summary).toBe("Summary text.");
    expect(parsed?.key_findings).toHaveLength(1);
    expect(parsed?.entities[0].name).toBe("Council");
    expect(parsed?.topics).toEqual(["budget"]);
  });

  it("returns null for empty or invalid payloads", () => {
    expect(parseAnalysisResultPayload(null)).toBeNull();
    expect(parseAnalysisResultPayload({})).toBeNull();
    expect(
      parseAnalysisResultPayload({
        executive_summary: "ok",
        key_findings: "bad",
      })
    ).toBeNull();
  });

  it("handles empty collections without inventing content", () => {
    const parsed = parseAnalysisResultPayload({
      executive_summary: "Only a summary.",
      key_findings: [],
      entities: [],
      important_dates_and_figures: [],
      topics: [],
    });
    expect(parsed?.key_findings).toEqual([]);
    expect(parsed?.topics).toEqual([]);
  });
});

describe("messageForAnalysisError", () => {
  it("maps backend status codes to useful messages", () => {
    expect(messageForAnalysisError(new ApiError("missing key", 503, null))).toMatch(
      /missing key|not configured/i
    );
    expect(messageForAnalysisError(new ApiError("timed out", 504, null))).toMatch(
      /timed out/i
    );
    expect(messageForAnalysisError(new ApiError("too large", 413, null))).toMatch(
      /too large|limits/i
    );
    expect(
      messageForAnalysisError(
        new ApiError("already running", 409, { insight_id: 9, message: "already running" })
      )
    ).toMatch(/already running/i);
  });

  it("detects network interruptions", () => {
    const err = new TypeError("Failed to fetch");
    expect(messageForAnalysisError(err)).toMatch(/keeps running/);
  });
});

describe("job progress", () => {
  const item = (analysis_status: string, extra = {}) =>
    ({ analysis_status, ...extra }) as InsightHistoryItem;

  it("treats queued and processing as active", () => {
    expect(["queued", "processing"].every((s) => isActive(item(s)))).toBe(true);
    expect(["completed", "failed", "cancelled"].some((s) => isActive(item(s)))).toBe(false);
  });

  it("describes progress", () => {
    expect(progressText(item("queued"))).toMatch(/waiting/i);
    expect(progressText(item("processing", { progress_done: 2, progress_total: 5 }))).toBe(
      "2 of 5 steps finished."
    );
  });
});
