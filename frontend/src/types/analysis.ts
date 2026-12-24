/**
 * Types matching backend analysis schemas:
 * - app.ai.schemas.analysis (result_json payload)
 * - app.schemas.insights (InsightDetailResponse / history)
 */

export type AnalysisStatus = 
  | "queued"
  | "processing"
  | "completed"
  | "failed"
  | "cancelled";

export interface AnalysisFinding {
  title: string;
  description: string;
  supporting_evidence: string;
  source_location?: string | null;
  confidence?: number | null;
}

export interface AnalysisEntity {
  name: string;
  entity_type: string;
  description?: string | null;
}

export interface AnalysisDateFigure {
  value: string;
  label: string;
  context: string;
  source_evidence: string;
}

/** Structured payload stored in Insight.result_json when completed. */
export interface AnalysisResultPayload {
  executive_summary: string;
  key_findings: AnalysisFinding[];
  entities: AnalysisEntity[];
  important_dates_and_figures: AnalysisDateFigure[];
  topics: string[];
}

export interface InsightHistoryItem {
  id: number;
  document_id: number;
  analysis_status: AnalysisStatus;
  provider: string | null;
  model_name: string | null;
  prompt_version: string | null;
  input_hash: string | null;
  generated_at: string;
  completed_at: string | null;
  error_message: string | null;
  summary: string | null;
  progress_done?: number | null;
  progress_total?: number | null;
}

export interface InsightHistoryResponse {
  document_id: number;
  items: InsightHistoryItem[];
}

export interface InsightDetail {
  id: number;
  document_id: number;
  analysis_status: AnalysisStatus;
  provider: string | null;
  model_name: string | null;
  prompt_version: string | null;
  input_hash: string | null;
  generated_at: string;
  completed_at: string | null;
  error_message: string | null;
  summary: string | null;
  progress_done?: number | null;
  progress_total?: number | null;
  result_json: AnalysisResultPayload | Record<string, unknown> | null;
}
