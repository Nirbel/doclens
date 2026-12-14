/** What an answer is made of, and how sure we are. Pure functions: the UI only displays them. */

import type { Abstain, Claim, DocMeta, Retrieval, Stage, Turn } from "./types";

export function newTurn(id: string, question: string): Turn {
  return {
    id,
    question,
    status: "streaming",
    stages: [],
    retrieval: null,
    claims: [],
    abstain: null,
    error: null,
    model: null,
    seconds: null,
  };
}

/** Folds one server event into the turn. Unknown events are ignored, so the API can add more. */
export function applyEvent(turn: Turn, name: string, data: unknown): Turn {
  switch (name) {
    case "stage":
      return { ...turn, stages: [...turn.stages, data as Stage] };
    case "retrieval":
      return { ...turn, retrieval: data as Retrieval };
    case "claim":
      return { ...turn, claims: [...turn.claims, data as Claim] };
    case "done": {
      const done = data as { model: string; seconds: number };
      return {
        ...turn,
        status: "done",
        model: done.model,
        seconds: done.seconds,
      };
    }
    case "abstain":
      return { ...turn, status: "abstain", abstain: data as Abstain };
    case "error":
      return {
        ...turn,
        status: "error",
        error: (data as { message: string }).message,
      };
    default:
      return turn;
  }
}

export type Confidence = "high" | "medium" | "none";

/**
 * Confidence comes from the quote checks and nothing else, never from the model's own rating.
 * High: every claim has its quote word for word. Medium: a quote matched only approximately,
 * or a claim was dropped because its quote was not in the document. None: no answer was given.
 */
export function confidenceOf(turn: Turn): Confidence {
  if (turn.status !== "done" || turn.claims.length === 0) return "none";
  const check = [...turn.stages]
    .reverse()
    .find((stage) => stage.name === "verify");
  const droppedAny =
    check !== undefined && (check.claimed ?? 0) > (check.verified ?? 0);
  const approximate = turn.claims.some((claim) => claim.method === "fuzzy");
  return droppedAny || approximate ? "medium" : "high";
}

/**
 * The document a saved quote belongs to. The same document uploaded again has a new id, so when
 * the id is gone a ready document with the same name stands in, and old chats get their pages back.
 */
export function findDoc(
  docs: DocMeta[],
  ref: { doc_id: string; doc_name: string },
): DocMeta | undefined {
  return (
    docs.find((d) => d.doc_id === ref.doc_id) ??
    docs.find((d) => d.name === ref.doc_name && d.status === "ready")
  );
}

export function answerText(turn: Turn): string {
  return turn.claims.map((claim) => claim.text).join(" ");
}

/** The server keeps no conversation: each request carries the last few answered turns. */
export function buildHistory(
  turns: Turn[],
): { question: string; answer: string }[] {
  return turns
    .filter((turn) => turn.status === "done")
    .slice(-6)
    .map((turn) => ({
      question: turn.question.slice(0, 2000),
      answer: answerText(turn).slice(0, 4000),
    }));
}

export function chatTitle(question: string): string {
  const flat = question.replace(/\s+/g, " ").trim();
  return flat.length > 60 ? `${flat.slice(0, 59)}…` : flat;
}

/** The seconds a named step took, or undefined when it did not run (shown as "skipped"). */
export function stageSeconds(
  turn: Turn,
  name: Stage["name"],
): number | undefined {
  return turn.stages.find((stage) => stage.name === name)?.seconds;
}

export function retrievalReference(turn: Turn): number | null {
  return turn.retrieval?.gate.score ?? null;
}
