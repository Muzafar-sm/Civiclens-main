/** Matches app.api.questions.QuestionResponse. */

export interface AnswerCitation {
  document_id: number;
  filename: string;
  page: number | null;
  /** Range in the document's raw_text, counted in Unicode characters. */
  char_start: number;
  char_end: number;
  quote: string;
}

export interface Question {
  id: number;
  text: string;
  status: "queued" | "processing" | "answered" | "insufficient" | "failed";
  answer: {
    statements: { text: string; citations: AnswerCitation[] }[];
    /** Statements removed because their quotation could not be verified. */
    dropped_statements: number;
  } | null;
  error_message: string | null;
  model_name: string | null;
  created_at: string;
  completed_at: string | null;
}
