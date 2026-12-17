import type {
  InsightDetail,
  InsightHistoryResponse,
} from "@/types/analysis";
import {
  ApiError,
  DocumentMetadata,
  DocumentStatusPayload,
  DuplicateDocumentError,
} from "@/types/documents";

const DEFAULT_API_BASE = "http://localhost:8000";

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/$/, "");
  }
  return DEFAULT_API_BASE;
}

function userFacingDetail(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (typeof record.message === "string" && record.message.trim()) {
      return record.message;
    }
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => {
          if (typeof item === "string") return item;
          if (item && typeof item === "object" && "msg" in item) {
            const msg = (item as { msg?: unknown }).msg;
            return typeof msg === "string" ? msg : null;
          }
          return null;
        })
        .filter((part): part is string => Boolean(part));
      if (parts.length) {
        return parts.join("; ");
      }
    }
  }
  return fallback;
}

async function parseDetail(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      const body = await response.json();
      if (body && typeof body === "object" && "detail" in body) {
        return (body as { detail: unknown }).detail;
      }
      return body;
    } catch {
      return null;
    }
  }
  try {
    const text = await response.text();
    return text || null;
  } catch {
    return null;
  }
}

async function raiseForStatus(response: Response, fallback: string): Promise<never> {
  const detail = await parseDetail(response);

  if (response.status === 409 && detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (typeof record.existing_id === "number") {
      throw new DuplicateDocumentError(
        record.existing_id,
        userFacingDetail(detail, "A document with the same content already exists."),
        detail
      );
    }
  }

  throw new ApiError(userFacingDetail(detail, fallback), response.status, detail);
}

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  fallbackError = "Request failed"
): Promise<T> {
  const response = await fetch(`${getApiBaseUrl()}${path}`, init);
  if (!response.ok) {
    await raiseForStatus(response, fallbackError);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function uploadDocument(file: File): Promise<DocumentMetadata> {
  const formData = new FormData();
  formData.append("file", file);
  return requestJson<DocumentMetadata>(
    "/api/documents/upload",
    { method: "POST", body: formData },
    "Failed to upload document"
  );
}

export async function listDocuments(): Promise<DocumentMetadata[]> {
  return requestJson<DocumentMetadata[]>(
    "/api/documents",
    { method: "GET" },
    "Failed to load documents"
  );
}

export async function getDocument(
  id: number,
  options?: { includeText?: boolean }
): Promise<DocumentMetadata> {
  const query = options?.includeText ? "?include_text=true" : "";
  return requestJson<DocumentMetadata>(
    `/api/documents/${id}${query}`,
    { method: "GET" },
    "Failed to load document"
  );
}

export async function getDocumentStatus(id: number): Promise<DocumentStatusPayload> {
  return requestJson<DocumentStatusPayload>(
    `/api/documents/${id}/status`,
    { method: "GET" },
    "Failed to load document status"
  );
}

export async function deleteDocument(id: number): Promise<void> {
  await requestJson<void>(
    `/api/documents/${id}`,
    { method: "DELETE" },
    "Failed to delete document"
  );
}

/** Explicit synchronous AI analysis. Creates a new Insight each call. */
export async function analyzeDocument(id: number): Promise<InsightDetail> {
  return requestJson<InsightDetail>(
    `/api/documents/${id}/analyze`,
    { method: "POST" },
    "Failed to analyse document"
  );
}

export async function listDocumentInsights(
  id: number
): Promise<InsightHistoryResponse> {
  return requestJson<InsightHistoryResponse>(
    `/api/documents/${id}/insights`,
    { method: "GET" },
    "Failed to load analysis history"
  );
}

/**
 * Latest successful analysis by backend completed_at ordering.
 * Returns null when the backend responds 404 (no successful analysis).
 */
export async function getLatestDocumentInsight(
  id: number
): Promise<InsightDetail | null> {
  const response = await fetch(
    `${getApiBaseUrl()}/api/documents/${id}/insights/latest`,
    { method: "GET" }
  );
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    await raiseForStatus(response, "Failed to load latest analysis");
  }
  return (await response.json()) as InsightDetail;
}

export async function getDocumentInsight(
  documentId: number,
  insightId: number
): Promise<InsightDetail> {
  return requestJson<InsightDetail>(
    `/api/documents/${documentId}/insights/${insightId}`,
    { method: "GET" },
    "Failed to load analysis"
  );
}

export function formatByteSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString();
}

export function statusLabel(status: string): string {
  switch (status) {
    case "ready":
      return "Ready";
    case "needs_ocr":
      return "Needs OCR";
    case "failed":
      return "Failed";
    case "processing":
      return "Processing";
    case "uploaded":
      return "Uploaded";
    default:
      return status;
  }
}
