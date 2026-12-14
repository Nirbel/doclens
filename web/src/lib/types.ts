/** Shapes the API sends. They mirror api/app/models.py; the API is the source of truth. */

export type DocStatus =
  "queued" | "extracting" | "embedding" | "ready" | "failed";

export interface DocMeta {
  doc_id: string;
  name: string;
  status: DocStatus;
  progress: number;
  pages: number;
  chunks: number;
  language: "he" | "en" | "unknown";
  empty_pages: number[];
  picture_pages?: number[];
  warnings: string[];
  error: string | null;
  expires_at: number | null;
}

/** A rectangle on a page, as fractions (0..1) of its width and height from the top left. */
export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Claim {
  text: string;
  chunk_id: string;
  doc_id: string;
  doc_name: string;
  page: number;
  quote: string;
  method: "exact" | "fuzzy";
  score: number;
  rects: Rect[];
  /** "picture": the quote is a description of a drawing or photo, so nothing is highlighted. */
  kind?: "text" | "picture";
}

export interface LegScore {
  rank: number;
  score: number;
}

export interface Hit {
  id: string;
  doc_id: string;
  doc_name: string;
  page: number;
  score: number;
  legs: Record<string, LegScore>;
}

export interface Retrieval {
  gate: { status: string; score: number | null; floor: number | null };
  trace: Record<string, unknown>;
  hits: Hit[];
}

/** One finished pipeline step. Which fields are set depends on `name`. */
export interface Stage {
  name: "rewrite" | "retrieve" | "lookup" | "draft" | "verify" | "locate";
  seconds?: number;
  model?: string;
  /** Titles the answer was pointed to ("see ...") and the pages found for them. */
  titles?: string[];
  pages?: number[];
  claimed?: number;
  verified?: number;
}

export type AbstainReason =
  "nothing_relevant" | "not_in_documents" | "no_verified_claim";

export interface Abstain {
  reason: AbstainReason;
  nearby: { doc_id: string; doc_name: string; page: number }[];
}

/** One question and what came back. This is also what a saved chat stores. */
export interface Turn {
  id: string;
  question: string;
  status: "streaming" | "done" | "abstain" | "error";
  stages: Stage[];
  retrieval: Retrieval | null;
  claims: Claim[];
  abstain: Abstain | null;
  error: string | null;
  model: string | null;
  seconds: number | null;
}

export interface ChatSummary {
  id: string;
  title: string;
  updated_at: number;
}

export interface Passage {
  id: string;
  doc_id: string;
  doc_name: string;
  page: number;
  text: string;
}
