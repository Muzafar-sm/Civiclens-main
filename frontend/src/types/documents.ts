/** Types matching backend DocumentMetadataResponse / DocumentStatusResponse. */

export type DocumentStatus =
  | "uploaded"
  | "processing"
  | "ready"
  | "needs_ocr"
  | "failed"
  | string;

export interface DocumentMetadata {
  id: number;
  filename: string;
  status: DocumentStatus;
  content_type: string | null;
  byte_size: number;
  word_count: number | null;
  page_count: number | null;
  ingested_at: string;
  updated_at: string;
  error_message: string | null;
  raw_text?: string | null;
}

export interface DocumentStatusPayload {
  id: number;
  status: DocumentStatus;
  error_message: string | null;
  updated_at: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class DuplicateDocumentError extends ApiError {
  readonly existingId: number;

  constructor(existingId: number, message: string, detail: unknown) {
    super(message, 409, detail);
    this.name = "DuplicateDocumentError";
    this.existingId = existingId;
  }
}
