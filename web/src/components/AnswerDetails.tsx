"use client";

import { ChevronDown, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useT } from "@/lib/store";
import { confidenceOf, retrievalReference, stageSeconds } from "@/lib/turn";
import type { Turn } from "@/lib/types";
import { cn } from "@/lib/utils";

const CHIP = {
  high: "bg-ok text-ok-foreground",
  medium: "bg-warn text-warn-foreground",
  none: "bg-bad text-bad-foreground",
} as const;

/** How sure we are, and why. The rule is mechanical, so the reason can be stated plainly. */
export function ConfidenceBadge({ turn }: { turn: Turn }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const level = confidenceOf(turn);
  const check = [...turn.stages].reverse().find((s) => s.name === "verify");
  const total = Math.max(turn.claims.length, check?.claimed ?? 0);
  const exact = turn.claims.filter((c) => c.method === "exact").length;
  const reference = retrievalReference(turn);

  return (
    <div className="text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1",
            CHIP[level],
          )}
        >
          <ShieldCheck className="size-3.5" aria-hidden />
          {t("confidence")}: {t(level)}
        </span>
        {level !== "none" && (
          <span className="text-muted-foreground">
            {t("claimsBacked", { ok: exact, all: total })}
          </span>
        )}
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="text-accent-text underline-offset-4 hover:underline"
        >
          {t("why")}
        </button>
      </div>
      {open && (
        <div className="mt-2 space-y-1 rounded-lg border bg-card p-3 text-muted-foreground">
          <p>
            {t(
              level === "high"
                ? "whyHigh"
                : level === "medium"
                  ? "whyMedium"
                  : "whyNone",
            )}
          </p>
          {reference !== null && (
            <p>{t("closestMatch", { n: reference.toFixed(2) })}</p>
          )}
        </div>
      )}
    </div>
  );
}

/** The pipeline steps that ran, with their time. Steps that did not run are shown as skipped. */
export function ToolsUsed({ turn }: { turn: Turn }) {
  const t = useT();
  // A lookup makes a second draft, and that one is the answer the reader sees.
  const draft = [...turn.stages].reverse().find((s) => s.name === "draft");
  const check = [...turn.stages].reverse().find((s) => s.name === "verify");
  const seconds = (value: number | undefined) =>
    value === undefined ? "" : ` ${value}s`;
  const steps: { label: string; detail?: string; ran: boolean }[] = [];
  if (turn.stages.some((s) => s.name === "rewrite")) {
    steps.push({
      label: t("toolRewrite"),
      detail: seconds(stageSeconds(turn, "rewrite")),
      ran: true,
    });
  }
  steps.push(
    {
      label: t("toolSearch"),
      detail: seconds(stageSeconds(turn, "retrieve")),
      ran: turn.stages.some((s) => s.name === "retrieve"),
    },
  );
  // Shown only when the lookup found something to add: otherwise nothing was looked at.
  if (turn.stages.some((s) => s.name === "lookup" && (s.pages?.length ?? 0) > 0)) {
    steps.push({
      label: t("toolLookup"),
      detail: seconds(stageSeconds(turn, "lookup")),
      ran: true,
    });
  }
  steps.push(
    {
      label: draft?.model
        ? `${t("toolModel")} ${draft.model.split("/").pop()}`
        : t("toolModel"),
      detail: seconds(draft?.seconds),
      ran: draft !== undefined,
    },
    {
      label: t("toolVerify"),
      detail: check ? ` ${check.verified}/${check.claimed}` : "",
      ran: check !== undefined,
    },
    {
      label: t("toolLocate"),
      detail: seconds(stageSeconds(turn, "locate")),
      ran: turn.stages.some((s) => s.name === "locate"),
    },
  );

  return (
    <div>
      <p className="mb-1.5 text-xs tracking-wide text-muted-foreground uppercase">
        {t("toolsUsed")}
      </p>
      <ul className="flex flex-wrap gap-1.5 font-mono text-xs">
        {steps.map((step) => (
          <li
            key={step.label}
            className={cn(
              "rounded-md border px-2 py-1",
              step.ran ? "bg-card" : "border-dashed text-muted-foreground",
            )}
          >
            {step.label}
            {step.ran ? step.detail : ` · ${t("skipped")}`}
          </li>
        ))}
      </ul>
    </div>
  );
}

const fmt = (leg: { rank: number; score: number } | undefined) =>
  leg ? `#${leg.rank} · ${leg.score.toFixed(2)}` : "–";

/** What Qdrant was asked and what it returned, so the search is not a black box. */
export function Inspector({ turn }: { turn: Turn }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const retrieval = turn.retrieval;
  if (!retrieval) return null;

  return (
    <div className="rounded-lg border bg-card">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between px-3 py-2 text-sm"
      >
        {t("inspector")}
        <ChevronDown
          className={cn("size-4 transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </button>
      {open && (
        <div className="space-y-3 border-t p-3 text-xs">
          <div>
            <p className="mb-1 text-muted-foreground">{t("filter")}</p>
            <pre
              dir="ltr"
              className="max-h-56 overflow-auto rounded-md bg-background p-2 font-mono"
            >
              {JSON.stringify(retrieval.trace, null, 2)}
            </pre>
          </div>
          <div className="overflow-x-auto">
            <p className="mb-1 text-muted-foreground">{t("hits")}</p>
            <table className="w-full min-w-120 text-start font-mono">
              <thead className="text-muted-foreground">
                <tr>
                  {(
                    [
                      "colDoc",
                      "colPage",
                      "colDense",
                      "colWords",
                      "colGrams",
                      "colFused",
                    ] as const
                  ).map((key) => (
                    <th
                      key={key}
                      scope="col"
                      className="py-1 pe-3 text-start font-normal"
                    >
                      {t(key)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {retrieval.hits.map((hit) => (
                  <tr key={hit.id} className="border-t">
                    <td className="max-w-40 truncate py-1 pe-3" dir="auto">
                      {hit.doc_name}
                    </td>
                    <td className="pe-3">{hit.page}</td>
                    <td className="pe-3">{fmt(hit.legs.dense)}</td>
                    <td className="pe-3">{fmt(hit.legs.words)}</td>
                    <td className="pe-3">{fmt(hit.legs.grams)}</td>
                    <td>{hit.score.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
