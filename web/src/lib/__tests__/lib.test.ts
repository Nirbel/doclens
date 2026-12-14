import { describe, expect, it, vi } from "vitest";
import { MESSAGES, translate } from "../i18n";
import { parseSse } from "../sse";
import { newChatId } from "../store";
import {
  answerText,
  applyEvent,
  buildHistory,
  chatTitle,
  confidenceOf,
  findDoc,
  newTurn,
  stageSeconds,
} from "../turn";
import type { Claim, DocMeta, Turn } from "../types";

const claim = (over: Partial<Claim> = {}): Claim => ({
  text: "Inspect every 500 hours.",
  chunk_id: "c1",
  doc_id: "d1",
  doc_name: "manual.pdf",
  page: 3,
  quote: "must be inspected every 500 operating hours",
  method: "exact",
  score: 100,
  rects: [],
  ...over,
});

function finished(
  claims: Claim[],
  verify = { claimed: claims.length, verified: claims.length },
) {
  let turn = newTurn("t1", "how often?");
  turn = applyEvent(turn, "stage", { name: "verify", ...verify });
  claims.forEach((c) => (turn = applyEvent(turn, "claim", c)));
  return applyEvent(turn, "done", { model: "groq/x", seconds: 1.2 });
}

describe("parseSse", () => {
  it("returns whole events and keeps the unfinished tail", () => {
    const text =
      'event: stage\ndata: {"name":"retrieve"}\n\nevent: claim\ndata: {"a"';
    const { events, rest } = parseSse(text);
    expect(events).toEqual([{ name: "stage", data: { name: "retrieve" } }]);
    expect(rest).toBe('event: claim\ndata: {"a"');
  });

  it("completes the event once the rest of it arrives", () => {
    const first = parseSse('event: done\ndata: {"claims"');
    const second = parseSse(first.rest + ":1}\n\n");
    expect(second.events).toEqual([{ name: "done", data: { claims: 1 } }]);
  });

  it("keeps Hebrew intact", () => {
    const { events } = parseSse(
      'event: claim\ndata: {"text":"כל 500 שעות"}\n\n',
    );
    expect(events[0].data).toEqual({ text: "כל 500 שעות" });
  });
});

describe("applyEvent", () => {
  it("builds a turn from the event stream", () => {
    const turn = finished([claim()]);
    expect(turn.status).toBe("done");
    expect(turn.claims).toHaveLength(1);
    expect(turn.model).toBe("groq/x");
  });

  it("marks an abstain and an error, and ignores events it does not know", () => {
    const base = newTurn("t", "q");
    const abstained = applyEvent(base, "abstain", {
      reason: "not_in_documents",
      nearby: [],
    });
    expect(abstained.status).toBe("abstain");
    expect(applyEvent(base, "error", { message: "busy" }).error).toBe("busy");
    expect(applyEvent(base, "future-event", {})).toBe(base);
  });
});

describe("confidenceOf", () => {
  it("is high when every claim has its exact quote", () => {
    expect(confidenceOf(finished([claim(), claim()]))).toBe("high");
  });

  it("is medium when a quote matched only approximately", () => {
    expect(confidenceOf(finished([claim({ method: "fuzzy" })]))).toBe("medium");
  });

  it("is medium when a claim was dropped by the quote check", () => {
    expect(confidenceOf(finished([claim()], { claimed: 2, verified: 1 }))).toBe(
      "medium",
    );
  });

  it("is none for an abstain or an unfinished answer", () => {
    const abstained = applyEvent(newTurn("t", "q"), "abstain", {
      reason: "nothing_relevant",
      nearby: [],
    });
    expect(confidenceOf(abstained)).toBe("none");
    expect(confidenceOf(newTurn("t", "q"))).toBe("none");
  });

  it("uses the last quote check when the model was asked twice", () => {
    let turn = newTurn("t", "q");
    turn = applyEvent(turn, "stage", {
      name: "verify",
      claimed: 1,
      verified: 0,
    });
    turn = applyEvent(turn, "stage", {
      name: "verify",
      claimed: 1,
      verified: 1,
    });
    turn = applyEvent(turn, "claim", claim());
    expect(
      confidenceOf(applyEvent(turn, "done", { model: "m", seconds: 1 })),
    ).toBe("high");
  });
});

describe("history and titles", () => {
  const turns: Turn[] = Array.from({ length: 8 }, (_, i) => ({
    ...finished([claim({ text: `Answer ${i}` })]),
    question: `Question ${i}`,
  }));

  it("sends the last six answered turns", () => {
    const history = buildHistory(turns);
    expect(history).toHaveLength(6);
    expect(history[0]).toEqual({ question: "Question 2", answer: "Answer 2" });
  });

  it("leaves out turns that were not answered", () => {
    const abstained = applyEvent(newTurn("x", "nothing"), "abstain", {
      reason: "nothing_relevant",
      nearby: [],
    });
    expect(buildHistory([abstained])).toEqual([]);
  });

  it("joins claims into the answer text and shortens long titles", () => {
    expect(
      answerText(finished([claim({ text: "A." }), claim({ text: "B." })])),
    ).toBe("A. B.");
    expect(chatTitle("  What   is\nthe warranty? ")).toBe(
      "What is the warranty?",
    );
    expect(chatTitle("x".repeat(100))).toHaveLength(60);
  });

  it("reports a step's seconds, or undefined when it was skipped", () => {
    const turn = applyEvent(newTurn("t", "q"), "stage", {
      name: "retrieve",
      seconds: 0.4,
    });
    expect(stageSeconds(turn, "retrieve")).toBe(0.4);
    expect(stageSeconds(turn, "locate")).toBeUndefined();
  });
});

describe("translations", () => {
  it("has the same placeholders in both languages", () => {
    const names = (text: string) =>
      [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const key of Object.keys(
      MESSAGES.en,
    ) as (keyof typeof MESSAGES.en)[]) {
      expect(names(MESSAGES.he[key]), key).toEqual(names(MESSAGES.en[key]));
    }
  });

  it("fills placeholders and leaves unknown ones visible", () => {
    expect(translate("en", "pageOf", { n: 2, total: 9 })).toBe("Page 2 of 9");
    expect(translate("he", "pageOf", { n: 2, total: 9 })).toBe("עמוד 2 מתוך 9");
    expect(translate("en", "pageOf", { n: 2 })).toBe("Page 2 of {total}");
  });
});

describe("findDoc", () => {
  const doc = (over: Partial<DocMeta>): DocMeta => ({
    doc_id: "d1",
    name: "manual.pdf",
    status: "ready",
    progress: 1,
    pages: 3,
    chunks: 3,
    language: "en",
    empty_pages: [],
    warnings: [],
    error: null,
    expires_at: null,
    ...over,
  });
  const ref = { doc_id: "gone", doc_name: "manual.pdf" };

  it("prefers the document with the same id", () => {
    const docs = [doc({ doc_id: "other" }), doc({ doc_id: "gone" })];
    expect(findDoc(docs, ref)?.doc_id).toBe("gone");
  });

  it("falls back to a ready document with the same name, so a re-upload restores old chats", () => {
    expect(findDoc([doc({ doc_id: "new" })], ref)?.doc_id).toBe("new");
  });

  it("finds nothing for a different name or a document still indexing", () => {
    expect(findDoc([doc({ name: "other.pdf" })], ref)).toBeUndefined();
    expect(findDoc([doc({ status: "embedding" })], ref)).toBeUndefined();
    expect(findDoc([], ref)).toBeUndefined();
  });
});

describe("newChatId", () => {
  it("works without crypto.randomUUID, which plain HTTP on a server does not have", () => {
    vi.stubGlobal("crypto", {
      getRandomValues: crypto.getRandomValues.bind(crypto),
    });
    const [first, second] = [newChatId(), newChatId()];
    vi.unstubAllGlobals();
    expect(first).toMatch(/^[0-9a-f]{32}$/);
    expect(second).not.toBe(first);
  });
});
