/** Matches app.api.search.SearchResponse. */

export interface SearchPassage {
  chunk_id: number;
  document_id: number;
  filename: string;
  page: number | null;
  heading: string | null;
  /** Range in the document's raw_text, counted in Unicode characters. */
  char_start: number;
  char_end: number;
  text: string;
  score: number;
}

export interface SearchResponse {
  /** "all": every term matched. "any": only some did. */
  match: "all" | "any" | "none";
  notices: string[];
  passages: SearchPassage[];
}
