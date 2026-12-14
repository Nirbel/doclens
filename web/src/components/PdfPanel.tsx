"use client";

import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useStore, useT, type Viewer } from "@/lib/store";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

/** The page as a picture, with the quote highlighted from the rectangles the API computed. */
function PdfBody({ viewer }: { viewer: Viewer }) {
  const t = useT();
  const [page, setPage] = useState(viewer.page);
  const [total, setTotal] = useState(0);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const close = useStore((s) => s.closeViewer);
  // react-pdf reloads the file whenever this object changes, so it is built once per document.
  const file = useMemo(
    () => ({ url: api.fileUrl(viewer.docId), withCredentials: true }),
    [viewer.docId],
  );

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const observer = new ResizeObserver(() =>
      setWidth(Math.floor(element.clientWidth)),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const highlighted = page === viewer.page ? viewer.rects : [];

  return (
    <>
      <header className="flex items-center gap-2 border-b px-3 py-2">
        <p
          className="min-w-0 flex-1 truncate text-sm font-medium"
          dir="auto"
          title={viewer.docName}
        >
          {viewer.docName}
        </p>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("prevPage")}
          disabled={page <= 1}
          onClick={() => setPage(page - 1)}
        >
          <ChevronLeft className="rtl:rotate-180" aria-hidden />
        </Button>
        <span
          className="text-xs whitespace-nowrap text-muted-foreground"
          aria-live="polite"
        >
          {t("pageOf", { n: page, total: total || "…" })}
        </span>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("nextPage")}
          disabled={total > 0 && page >= total}
          onClick={() => setPage(page + 1)}
        >
          <ChevronRight className="rtl:rotate-180" aria-hidden />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("closeViewer")}
          onClick={close}
        >
          <X aria-hidden />
        </Button>
      </header>
      <div
        ref={box}
        className="min-h-0 flex-1 overflow-auto bg-background p-3"
        dir="ltr"
      >
        {failed ? (
          <p className="text-sm text-destructive" role="alert">
            {t("pdfFailed")}
          </p>
        ) : (
          <Document
            file={file}
            loading={
              <p className="text-sm text-muted-foreground">{t("loadingPdf")}</p>
            }
            error={null}
            onLoadSuccess={({ numPages }) => setTotal(numPages)}
            onLoadError={() => setFailed(true)}
          >
            {width > 0 && (
              <div className="relative bg-white" style={{ width: width - 24 }}>
                <Page
                  pageNumber={page}
                  width={width - 24}
                  renderTextLayer={false}
                  renderAnnotationLayer={false}
                />
                {highlighted.map((rect, i) => (
                  <div
                    key={i}
                    data-testid="highlight"
                    className="pointer-events-none absolute rounded-sm bg-mark/70 mix-blend-multiply"
                    style={{
                      left: `${rect.x * 100}%`,
                      top: `${rect.y * 100}%`,
                      width: `${rect.w * 100}%`,
                      height: `${rect.h * 100}%`,
                    }}
                  />
                ))}
              </div>
            )}
          </Document>
        )}
      </div>
    </>
  );
}

export default function PdfPanel() {
  const viewer = useStore((s) => s.viewer);
  if (!viewer) return null;
  return (
    <aside
      aria-label={viewer.docName}
      className="fixed inset-0 z-30 flex flex-col bg-sidebar md:static md:inset-auto md:z-auto md:w-[30rem] md:shrink-0 md:border-s"
    >
      <PdfBody key={viewer.key} viewer={viewer} />
    </aside>
  );
}
