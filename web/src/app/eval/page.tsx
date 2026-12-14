"use client";

import { ArrowLeft, Download, Play } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { applyLang, savedLang, useStore, useT } from "@/lib/store";

interface CaseResult {
  id: string;
  language: string;
  answerable: boolean;
  rank: number | null;
  abstained: boolean | null;
  cited_correctly: boolean | null;
  errored: boolean;
}

interface Report {
  name: string;
  mode: string;
  metrics: Record<string, unknown>;
  cases: CaseResult[];
}

/** The same eval as `python -m scripts.run_eval`, started from a JSON file in the browser. */
export default function EvalPage() {
  const t = useT();
  const [spec, setSpec] = useState<unknown>(null);
  const [fileName, setFileName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<{
    done: number;
    total: number;
  } | null>(null);
  const [report, setReport] = useState<Report | null>(null);

  useEffect(() => {
    const lang = savedLang();
    useStore.setState({ lang });
    applyLang(lang);
  }, []);

  const choose = async (file: File | undefined) => {
    if (!file) return;
    setReport(null);
    try {
      setSpec(JSON.parse(await file.text()));
      setFileName(file.name);
      setError(null);
    } catch {
      setSpec(null);
      setError(t("evalBad"));
    }
  };

  const run = async () => {
    setReport(null);
    setError(null);
    try {
      await api.runEval(spec, ({ data }) => {
        const event = data as {
          type: string;
          done?: number;
          total?: number;
          report?: Report;
        };
        if (event.type === "case")
          setProgress({ done: event.done ?? 0, total: event.total ?? 0 });
        if (event.type === "report" && event.report) setReport(event.report);
      });
    } catch (failure) {
      setError((failure as Error).message);
    }
    setProgress(null);
  };

  const download = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
    );
    link.download = "report.json";
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <main className="mx-auto max-w-3xl space-y-6 px-4 py-8">
      <Link
        href="/"
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4 rtl:rotate-180" aria-hidden /> {t("back")}
      </Link>
      <div>
        <h1 className="text-2xl font-semibold">{t("evalTitle")}</h1>
        <p className="text-muted-foreground">{t("evalSub")}</p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="inline-flex h-8 cursor-pointer items-center rounded-lg border border-input px-3 text-sm focus-within:outline-2 hover:bg-card">
          {t("evalChoose")}
          <input
            type="file"
            accept="application/json,.json"
            className="sr-only"
            onChange={(event) => void choose(event.target.files?.[0])}
          />
        </label>
        {fileName && (
          <span className="font-mono text-sm text-muted-foreground" dir="ltr">
            {fileName}
          </span>
        )}
        <Button
          onClick={() => void run()}
          disabled={spec === null || progress !== null}
        >
          <Play aria-hidden /> {t("evalRun")}
        </Button>
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {progress && (
        <div role="status">
          <p className="mb-1 text-sm">{t("evalRunning", progress)}</p>
          <progress
            className="h-2 w-full"
            value={progress.done}
            max={progress.total}
          />
        </div>
      )}

      {report && (
        <section className="space-y-5">
          <div className="flex items-center justify-between">
            <h2 className="font-medium" dir="auto">
              {report.name} · {report.mode}
            </h2>
            <Button size="sm" variant="outline" onClick={download}>
              <Download aria-hidden /> {t("evalDownload")}
            </Button>
          </div>
          <div>
            <h3 className="mb-1 text-xs tracking-wide text-muted-foreground uppercase">
              {t("evalMetrics")}
            </h3>
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3" dir="ltr">
              {Object.entries(report.metrics).map(([name, value]) => (
                <div key={name} className="rounded-lg border bg-card p-3">
                  <dt className="font-mono text-xs text-muted-foreground">
                    {name}
                  </dt>
                  <dd className="text-lg">
                    {value === null ? "–" : String(value)}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
          <div className="overflow-x-auto">
            <h3 className="mb-1 text-xs tracking-wide text-muted-foreground uppercase">
              {t("evalCases")}
            </h3>
            <table className="w-full text-start text-sm" dir="ltr">
              <thead className="text-muted-foreground">
                <tr>
                  <th scope="col" className="py-1 pe-3 text-start font-normal">
                    id
                  </th>
                  <th scope="col" className="pe-3 text-start font-normal">
                    lang
                  </th>
                  <th scope="col" className="pe-3 text-start font-normal">
                    {t("evalRank")}
                  </th>
                  <th scope="col" className="text-start font-normal">
                    {t("evalResult")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {report.cases.map((result) => (
                  <tr key={result.id} className="border-t">
                    <td className="py-1 pe-3 font-mono">{result.id}</td>
                    <td className="pe-3">{result.language}</td>
                    <td className="pe-3">{result.rank ?? "–"}</td>
                    <td>
                      {result.errored
                        ? "error"
                        : result.abstained === null
                          ? "–"
                          : result.abstained
                            ? "abstained"
                            : result.cited_correctly === false
                              ? "wrong page"
                              : "answered"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
