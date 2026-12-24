/**
 * Pure helpers for analysis UI. No fetch; no OpenAI.
 */

import { ApiError } from "@/types/documents";
import type {
  AnalysisFinding,
  AnalysisResultPayload,
  AnalysisStatus,
  InsightDetail,
  InsightHistoryItem,
} from "@/types/analysis";

export function analysisStatusLabel(status: AnalysisStatus | string): string {
  switch (status) {
    case "queued":
      return "Queued";
    case "cancelled":
      return "Cancelled";
    case "processing":
      return "Processing";
    case "completed":
      return "Completed";
    case "failed":
      return "Failed";
    default:
      return status;
  }
}

export function analysisStatusBadgeClass(status: AnalysisStatus | string): string {
  switch (status) {
    case "queued":
    case "processing":
      return "bg-blue-100 text-blue-800";
    case "completed":
      return "bg-green-100 text-green-800";
    case "failed":
      return "bg-red-100 text-red-800";
    default:
      return "bg-gray-100 text-gray-800";
  }
}

export function isActive(item: { analysis_status: string }): boolean {
  return item.analysis_status === "queued" || item.analysis_status === "processing";
}

export function progressText(item: InsightHistoryItem): string {
  if (item.analysis_status === "queued") return "Waiting for a worker to start.";
  if (!item.progress_total) return "Starting.";
  return `${item.progress_done ?? 0} of ${item.progress_total} steps finished.`;
}

export function hasActiveProcessing(
  history: InsightHistoryItem[],
  requestInFlight: boolean
): boolean {
  if (requestInFlight) return true;
  return history.some(isActive);
}

export function canAnalyseDocument(options: {
  documentStatus: string;
  hasExtractedText: boolean;
  history: InsightHistoryItem[];
  requestInFlight: boolean;
}): boolean {
  if (options.documentStatus !== "ready") return false;
  if (!options.hasExtractedText) return false;
  if (hasActiveProcessing(options.history, options.requestInFlight)) {
    return false;
  }
  return true;
}

export function whyCannotAnalyse(options: {
  documentStatus: string;
  hasExtractedText: boolean;
  history: InsightHistoryItem[];
  requestInFlight: boolean;
}): string | null {
  if (options.documentStatus !== "ready") {
    return `This document cannot be analysed while its ingestion status is “${options.documentStatus}”. Only documents with status “ready” and extracted text can be analysed.`;
  }
  if (!options.hasExtractedText) {
    return "This document has no usable extracted text to analyse.";
  }
  if (hasActiveProcessing(options.history, options.requestInFlight)) {
    return "An analysis is already in progress for this document. Wait for it to finish before starting another.";
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function parseFinding(value: unknown): AnalysisFinding | null {
  if (!isRecord(value)) return null;
  const title = asString(value.title);
  const description = asString(value.description);
  const supporting_evidence = asString(value.supporting_evidence);
  if (!title || !description || !supporting_evidence) return null;
  return {
    title,
    description,
    supporting_evidence,
    source_location:
      typeof value.source_location === "string" ? value.source_location : null,
    confidence:
      typeof value.confidence === "number" ? value.confidence : null,
  };
}

/** Safely parse backend result_json into a typed payload. Returns null if unusable. */
export function parseAnalysisResultPayload(
  value: unknown
): AnalysisResultPayload | null {
  if (!isRecord(value)) return null;
  const executive_summary = asString(value.executive_summary);
  if (!executive_summary) return null;
  if (!Array.isArray(value.key_findings)) return null;

  const key_findings = value.key_findings
    .map(parseFinding)
    .filter((item): item is AnalysisFinding => item !== null);

  const entities = Array.isArray(value.entities)
    ? value.entities
        .map((item) => {
          if (!isRecord(item)) return null;
          const name = asString(item.name);
          const entity_type = asString(item.entity_type);
          if (!name || !entity_type) return null;
          return {
            name,
            entity_type,
            description:
              typeof item.description === "string" ? item.description : null,
          };
        })
        .filter((item): item is NonNullable<typeof item> => item !== null)
    : [];

  const important_dates_and_figures = Array.isArray(
    value.important_dates_and_figures
  )
    ? value.important_dates_and_figures
        .map((item) => {
          if (!isRecord(item)) return null;
          const figureValue = asString(item.value);
          const label = asString(item.label);
          const context = asString(item.context);
          const source_evidence = asString(item.source_evidence);
          if (!figureValue || !label || !context || !source_evidence) {
            return null;
          }
          return {
            value: figureValue,
            label,
            context,
            source_evidence,
          };
        })
        .filter((item): item is NonNullable<typeof item> => item !== null)
    : [];

  const topics = Array.isArray(value.topics)
    ? value.topics.filter(
        (topic): topic is string =>
          typeof topic === "string" && Boolean(topic.trim())
      )
    : [];

  return {
    executive_summary,
    key_findings,
    entities,
    important_dates_and_figures,
    topics,
  };
}

export function resultFromInsight(
  insight: InsightDetail | null
): AnalysisResultPayload | null {
  if (!insight || insight.analysis_status !== "completed") return null;
  return parseAnalysisResultPayload(insight.result_json);
}

export function messageForAnalysisError(err: unknown): string {
  if (err instanceof ApiError) {
    switch (err.status) {
      case 404:
        return err.message || "Document or analysis was not found.";
      case 409:
        return (
          err.message ||
          "An analysis is already in progress for this document."
        );
      case 413:
        return (
          err.message ||
          "This document exceeds the configured analysis size limits."
        );
      case 422:
        return (
          err.message ||
          "This document cannot be analysed because usable text is missing."
        );
      case 503:
        return (
          err.message ||
          "AI analysis is not configured on the server (missing provider credentials)."
        );
      case 504:
        return (
          err.message ||
          "The analysis provider timed out. You can try again later."
        );
      case 502:
        return (
          err.message ||
          "The analysis provider failed. Check history for the failed attempt."
        );
      default:
        return err.message || "Analysis request failed.";
    }
  }
  if (err instanceof TypeError) {
    return "The CivicLens server cannot be reached. A queued analysis keeps running.";
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return "Analysis request failed.";
}
