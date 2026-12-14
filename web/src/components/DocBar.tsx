"use client";

import { AlertCircle, FileText, Loader2, X } from "lucide-react";
import { UploadButton } from "@/components/UploadButton";
import { useStore, useT } from "@/lib/store";
import { cn } from "@/lib/utils";

/** The documents in the library. A chip switches a document in or out of the search. */
export function DocBar() {
  const t = useT();
  const docs = useStore((s) => s.docs);
  const off = useStore((s) => s.off);
  const guest = useStore((s) => s.me?.guest);
  const { toggleDoc, removeDoc } = useStore.getState();

  return (
    <div className="border-b px-4 py-2">
      <ul
        className="flex flex-wrap items-center gap-2"
        aria-label={t("docsScope")}
      >
        {docs.map((doc) => {
          const working = ["queued", "extracting", "embedding"].includes(
            doc.status,
          );
          const active = doc.status === "ready" && !off.includes(doc.doc_id);
          return (
            <li
              key={doc.doc_id}
              className={cn(
                "flex items-center gap-1.5 rounded-full border py-1 ps-3 text-sm",
                guest ? "pe-3" : "pe-1",
                active
                  ? "border-accent-text/60 bg-card"
                  : "border-border text-muted-foreground",
                doc.status === "failed" && "border-destructive/60",
              )}
            >
              <button
                type="button"
                disabled={doc.status !== "ready"}
                aria-pressed={active}
                title={t("useDoc", { name: doc.name })}
                onClick={() => toggleDoc(doc.doc_id)}
                className="flex items-center gap-1.5"
              >
                {working ? (
                  <Loader2 className="size-3.5 animate-spin" aria-hidden />
                ) : doc.status === "failed" ? (
                  <AlertCircle
                    className="size-3.5 text-destructive"
                    aria-hidden
                  />
                ) : (
                  <FileText className="size-3.5" aria-hidden />
                )}
                <span className="max-w-48 truncate" dir="auto">
                  {doc.name}
                </span>
                <span className="text-xs text-muted-foreground">
                  {working
                    ? t("indexing", { n: Math.round(doc.progress * 100) })
                    : doc.status === "failed"
                      ? t("failed")
                      : t("pagesCount", { n: doc.pages })}
                </span>
              </button>
              {!guest && (
                <button
                  type="button"
                  aria-label={t("removeDoc", { name: doc.name })}
                  onClick={() => void removeDoc(doc.doc_id)}
                  className="rounded-full p-1 hover:bg-background hover:text-destructive"
                >
                  <X className="size-3.5" aria-hidden />
                </button>
              )}
            </li>
          );
        })}
        <li>
          <UploadButton />
        </li>
      </ul>
      {docs.some((d) => d.status === "failed") && (
        <p className="mt-1 text-xs text-destructive" role="status">
          {docs.find((d) => d.status === "failed")?.error}
        </p>
      )}
    </div>
  );
}
