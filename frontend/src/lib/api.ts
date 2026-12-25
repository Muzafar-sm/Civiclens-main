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
import type { Question } from "@/types/questions";
import type { SearchResponse } from "@/types/search";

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

export interface SessionUser {
  id: number;
  email: string;
}

interface SessionPayload {
  user: SessionUser;
  csrf_token: string;
}

// In memory only. The session itself lives in an HttpOnly cookie that
// JavaScript cannot read; neither value is ever put in web storage.
let csrfToken: string | null = null;
let sessionUserId: number | null = null;
let sessionListener: ((user: SessionUser | null) => void) | null = null;

/** Called with the user when the session changes, or null when it is lost. */
export function onSessionChange(
  listener: (user: SessionUser | null) => void
): () => void {
  sessionListener = listener;
  return () => {
    if (sessionListener === listener) sessionListener = null;
  };
}

function storeSession(session: SessionPayload | null): void {
  csrfToken = session?.csrf_token ?? null;
  sessionUserId = session?.user.id ?? null;
}

async function send(
  path: string,
  init: RequestInit,
  fallbackError: string
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (init.method !== "GET" && csrfToken) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
  if (response.ok) return response;
  try {
    return await raiseForStatus(response, fallbackError);
  } catch (err) {
    if (err instanceof ApiError && err.code === "session_required") {
      storeSession(null);
      sessionListener?.(null);
    }
    throw err;
  }
}

/** Every API call goes through here: cookie, CSRF header and session loss. */
async function request(
  path: string,
  init: RequestInit,
  fallbackError: string
): Promise<Response> {
  try {
    return await send(path, init, fallbackError);
  } catch (err) {
    if (!(err instanceof ApiError) || err.code !== "csrf_invalid") throw err;
    // The token is missing or belongs to a session replaced in another tab.
    // Refresh once, but never repeat the action as a different user.
    const previousUserId = sessionUserId;
    const user = await fetchSession();
    if (previousUserId !== null && user.id !== previousUserId) {
      sessionListener?.(user);
      throw err;
    }
    return send(path, init, fallbackError);
  }
}

export async function fetchSession(): Promise<SessionUser> {
  const response = await send(
    "/api/auth/session",
    { method: "GET" },
    "Failed to load session"
  );
  const session = (await response.json()) as SessionPayload;
  storeSession(session);
  return session.user;
}

export async function login(email: string, password: string): Promise<SessionUser> {
  const response = await send(
    "/api/auth/login",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    },
    "Failed to sign in"
  );
  const session = (await response.json()) as SessionPayload;
  storeSession(session);
  return session.user;
}

export async function logout(): Promise<void> {
  await request("/api/auth/logout", { method: "POST" }, "Failed to sign out");
  storeSession(null);
}

async function requestJson<T>(
  path: string,
  init: RequestInit = { method: "GET" },
  fallbackError = "Request failed"
): Promise<T> {
  const response = await request(path, init, fallbackError);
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

/** Queues an analysis and returns at once. Poll getDocumentInsight for the result. */
export async function analyzeDocument(id: number): Promise<InsightDetail> {
  return requestJson<InsightDetail>(
    `/api/documents/${id}/analyze`,
    { method: "POST" },
    "Failed to analyse document"
  );
}

export async function cancelAnalysis(
  documentId: number,
  insightId: number
): Promise<InsightDetail> {
  return requestJson<InsightDetail>(
    `/api/documents/${documentId}/insights/${insightId}/cancel`,
    { method: "POST" },
    "Failed to cancel analysis"
  );
}

export async function searchDocuments(
  query: string,
  limit: number
): Promise<SearchResponse> {
  return requestJson<SearchResponse>(
    "/api/search",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, limit }),
    },
    "Search failed"
  );
}

/** Stores the question and returns at once. Poll getQuestion for the answer. */
export async function askQuestion(
  question: string,
  documentId?: number
): Promise<Question> {
  return requestJson<Question>(
    "/api/questions",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, document_id: documentId }),
    },
    "Failed to ask the question"
  );
}

export async function getQuestion(id: number): Promise<Question> {
  return requestJson<Question>(
    `/api/questions/${id}`,
    { method: "GET" },
    "Failed to load the question"
  );
}

export async function listQuestions(documentId?: number): Promise<Question[]> {
  return requestJson<Question[]>(
    documentId === undefined
      ? "/api/questions"
      : `/api/questions?document_id=${documentId}`,
    { method: "GET" },
    "Failed to load questions"
  );
}

export async function deleteQuestion(id: number): Promise<void> {
  await requestJson<void>(
    `/api/questions/${id}`,
    { method: "DELETE" },
    "Failed to delete the question"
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
  try {
    return await requestJson<InsightDetail>(
      `/api/documents/${id}/insights/latest`,
      { method: "GET" },
      "Failed to load latest analysis"
    );
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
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
