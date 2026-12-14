"use client";

import {
  AlertTriangle,
  Copy,
  FileSearch,
  Image as ImageIcon,
  Layers,
  SearchX,
} from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Inspector,
  ConfidenceBadge,
  ToolsUsed,
} from "@/components/AnswerDetails";
import { api } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import { answerText, findDoc } from "@/lib/turn";
import type { Claim, DocMeta, Passage, Turn } from "@/lib/types";

function CitePill({ n, onClick }: { n: number; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`[${n}]`}
      className="mx-0.5 rounded bg-cite px-1.5 py-0.5 align-baseline font-mono text-xs text-cite-foreground hover:brightness-125"
    >
      {n}
    </button>
  );
}

/** One source: the quote as it appears in the document, and ways to see it in place. */
function Source({
  claim,
  n,
  doc,
}: {
  claim: Claim;
  n: number;
  doc: DocMeta | undefined;
}) {
  const t = useT();
  const openViewer = useStore((s) => s.openViewer);
  const [similar, setSimilar] = useState<Passage[] | null>(null);

  const open = (
    page: number,
    docId: string,
    docName: string,
    rects = claim.rects,
  ) => openViewer({ docId, docName, page, rects });

  return (
    <li className="rounded-lg border bg-card p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-cite px-1.5 py-0.5 font-mono text-xs text-cite-foreground">
          {n}
        </span>
        <span dir="auto" className="font-medium">
          {claim.doc_name}
        </span>
        <span className="text-muted-foreground">
          {t("pageShort", { n: claim.page })} ·{" "}
          {t(claim.method === "exact" ? "exact" : "approximate")}
        </span>
        {claim.kind === "picture" && (
          <span className="inline-flex items-center gap-1 text-muted-foreground">
            <ImageIcon aria-hidden className="size-3.5" /> {t("fromPicture")}
          </span>
        )}
      </div>
      <blockquote
        dir="auto"
        className="my-2 border-s-2 border-mark ps-3 text-muted-foreground"
      >
        “<mark className="bg-mark px-0.5 text-stone-900">{claim.quote}</mark>”
      </blockquote>
      {doc ? (
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => open(claim.page, doc.doc_id, doc.name)}
          >
            <FileSearch aria-hidden /> {t("openPage")}
          </Button>
          <Button
            size="sm"
            variant="outline"
            // The passage ids belong to the document that was indexed; a re-upload has new ones.
            disabled={doc.doc_id !== claim.doc_id}
            onClick={() =>
              void api
                .similar(claim.chunk_id)
                .then(setSimilar, () => setSimilar([]))
            }
          >
            <Layers aria-hidden /> {t("similar")}
          </Button>
        </div>
      ) : (
        <p className="text-xs text-warn-foreground">
          {t("pageUnavailable")}. {t("pageUnavailableWhy")}
        </p>
      )}
      {similar && (
        <ul className="mt-2 space-y-1.5 border-t pt-2">
          {similar.length === 0 && (
            <li className="text-muted-foreground">{t("similarNone")}</li>
          )}
          {similar.map((passage) => (
            <li key={passage.id} className="text-xs">
              <button
                type="button"
                className="text-start hover:text-accent-text"
                onClick={() =>
                  open(passage.page, passage.doc_id, passage.doc_name, [])
                }
              >
                <span className="font-medium" dir="auto">
                  {passage.doc_name}
                </span>{" "}
                · {t("pageShort", { n: passage.page })}
                <span className="block text-muted-foreground" dir="auto">
                  {passage.text.slice(0, 160)}…
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function Progress({ turn }: { turn: Turn }) {
  const t = useT();
  const step = turn.stages.some((s) => s.name === "draft")
    ? "checking"
    : turn.stages.some((s) => s.name === "retrieve")
      ? "drafting"
      : "searching";
  return (
    <p role="status" className="animate-pulse text-sm text-muted-foreground">
      {t(step)}
    </p>
  );
}

function Abstain({ turn }: { turn: Turn }) {
  const t = useT();
  const docs = useStore((s) => s.docs);
  const openViewer = useStore((s) => s.openViewer);
  const reason = turn.abstain?.reason ?? "not_in_documents";
  const text = {
    nothing_relevant: t("reasonNothing"),
    not_in_documents: t("reasonNotIn"),
    no_verified_claim: t("reasonNoQuote"),
  }[reason];
  return (
    <div className="space-y-3 rounded-xl border border-border-strong bg-card p-4">
      <div className="flex items-center gap-2 font-medium">
        <SearchX className="size-5 text-muted-foreground" aria-hidden />{" "}
        {t("abstainTitle")}
      </div>
      <p className="text-muted-foreground">{text}</p>
      <ConfidenceBadge turn={turn} />
      {turn.abstain && turn.abstain.nearby.length > 0 && (
        <div>
          <p className="mb-1.5 text-xs tracking-wide text-muted-foreground uppercase">
            {t("nearby")}
          </p>
          <div className="flex flex-wrap gap-2">
            {turn.abstain.nearby.map((place) => {
              const doc = findDoc(docs, place);
              return (
                <Button
                  key={`${place.doc_id}-${place.page}`}
                  size="sm"
                  variant="outline"
                  disabled={!doc}
                  onClick={() =>
                    doc &&
                    openViewer({
                      docId: doc.doc_id,
                      docName: doc.name,
                      page: place.page,
                      rects: [],
                    })
                  }
                >
                  {place.doc_name} · {t("pageShort", { n: place.page })}
                </Button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

/** navigator.clipboard exists only over HTTPS or on localhost, so there is an older way too. */
async function copyText(text: string) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  const area = document.createElement("textarea");
  area.value = text;
  document.body.append(area);
  area.select();
  document.execCommand("copy");
  area.remove();
}

export function TurnView({ turn }: { turn: Turn }) {
  const t = useT();
  const docs = useStore((s) => s.docs);
  const openViewer = useStore((s) => s.openViewer);
  const [copied, setCopied] = useState(false);
  const docFor = (claim: Claim) => findDoc(docs, claim);

  const copy = async () => {
    const sources = turn.claims
      .map(
        (c, i) =>
          `[${i + 1}] ${c.doc_name}, ${t("pageShort", { n: c.page })}: “${c.quote}”`,
      )
      .join("\n");
    await copyText(`${answerText(turn)}\n\n${sources}`);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <article className="space-y-4">
      <h2 dir="auto" className="text-xl font-semibold text-balance">
        {turn.question}
      </h2>

      {turn.status === "streaming" && <Progress turn={turn} />}

      {turn.claims.length > 0 && (
        <p dir="auto" className="text-base leading-relaxed">
          {turn.claims.map((claim, i) => (
            <span key={i}>
              {claim.text}
              <CitePill
                n={i + 1}
                onClick={() => {
                  const doc = docFor(claim);
                  if (doc) {
                    openViewer({
                      docId: doc.doc_id,
                      docName: doc.name,
                      page: claim.page,
                      rects: claim.rects,
                    });
                  }
                }}
              />{" "}
            </span>
          ))}
        </p>
      )}

      {turn.status === "done" && <ConfidenceBadge turn={turn} />}
      {turn.status === "abstain" && <Abstain turn={turn} />}
      {turn.status === "error" && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-destructive/50 bg-bad p-3 text-bad-foreground"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          <div>
            <p className="font-medium">{t("errorTitle")}</p>
            <p className="text-sm">{turn.error}</p>
          </div>
        </div>
      )}

      {turn.claims.length > 0 && (
        <section aria-label={t("citations")} className="space-y-2">
          <p className="text-xs tracking-wide text-muted-foreground uppercase">
            {t("citations")}
          </p>
          <ol className="space-y-2">
            {turn.claims.map((claim, i) => (
              <Source key={i} claim={claim} n={i + 1} doc={docFor(claim)} />
            ))}
          </ol>
        </section>
      )}

      {turn.status !== "streaming" && turn.status !== "error" && (
        <ToolsUsed turn={turn} />
      )}
      {turn.status !== "streaming" && <Inspector turn={turn} />}

      {turn.status === "done" && (
        <Button size="sm" variant="ghost" onClick={() => void copy()}>
          <Copy aria-hidden /> {copied ? t("copied") : t("copy")}
        </Button>
      )}
    </article>
  );
}
