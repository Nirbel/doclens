"use client";

import { Loader2, Menu } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Composer } from "@/components/Composer";
import { DocBar } from "@/components/DocBar";
import { EmptyChat } from "@/components/EmptyChat";
import { Sidebar } from "@/components/Sidebar";
import { TurnView } from "@/components/TurnView";
import { UploadButton } from "@/components/UploadButton";
import { Button } from "@/components/ui/button";
import { useStore, useT } from "@/lib/store";
import { findDoc } from "@/lib/turn";
import { cn } from "@/lib/utils";

// pdf.js needs the browser (it touches DOM classes on import), so it is never rendered on the server.
const PdfPanel = dynamic(() => import("@/components/PdfPanel"), { ssr: false });

const IN_PROGRESS = ["queued", "extracting", "embedding"];

export function AppShell() {
  const t = useT();
  const router = useRouter();
  const start = useStore((s) => s.start);
  const refreshDocs = useStore((s) => s.refreshDocs);
  const signedIn = useStore((s) => s.me !== null);
  const turns = useStore((s) => s.turns);
  const docs = useStore((s) => s.docs);
  const docsLoaded = useStore((s) => s.docsLoaded);
  const uploadError = useStore((s) => s.uploadError);
  const [menu, setMenu] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void start().then((ok) => ok || router.replace("/login"));
  }, [start, router]);

  // Poll fast while a document is being indexed, slowly otherwise.
  const indexing = docs.some((d) => IN_PROGRESS.includes(d.status));
  useEffect(() => {
    if (!signedIn) return;
    const timer = setInterval(
      () => void refreshDocs(),
      indexing ? 1000 : 15000,
    );
    return () => clearInterval(timer);
  }, [signedIn, indexing, refreshDocs]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [turns]);

  if (!signedIn) {
    return (
      <div className="grid h-dvh place-items-center" aria-busy="true">
        <Loader2
          className="size-6 animate-spin text-muted-foreground"
          aria-hidden
        />
      </div>
    );
  }

  const expired =
    docsLoaded &&
    turns.some((turn) => turn.claims.some((c) => !findDoc(docs, c)));

  return (
    <div className="flex h-dvh">
      <Sidebar
        className={cn(
          "fixed inset-y-0 start-0 z-20 md:static",
          menu ? "flex" : "hidden md:flex",
        )}
      />
      {menu && (
        <button
          type="button"
          aria-label={t("back")}
          className="fixed inset-0 z-10 bg-black/50 md:hidden"
          onClick={() => setMenu(false)}
        />
      )}
      <main className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center border-b md:hidden">
          <Button
            variant="ghost"
            size="icon-lg"
            aria-label={t("chats")}
            onClick={() => setMenu(!menu)}
          >
            <Menu aria-hidden />
          </Button>
          <span className="font-semibold">{t("appName")}</span>
        </div>
        {docs.length > 0 && <DocBar />}
        {uploadError && (
          <p
            role="alert"
            className="border-b px-4 py-2 text-sm text-destructive"
          >
            {uploadError}
          </p>
        )}
        {expired && (
          <div
            role="status"
            className="flex flex-wrap items-center gap-3 border-b bg-warn px-4 py-2 text-sm text-warn-foreground"
          >
            <span className="flex-1">{t("expiredBanner")}</span>
            <UploadButton />
          </div>
        )}
        <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
          {turns.length === 0 ? (
            <EmptyChat />
          ) : (
            <div className="mx-auto max-w-3xl space-y-10 px-4 py-8">
              {turns.map((turn) => (
                <TurnView key={turn.id} turn={turn} />
              ))}
            </div>
          )}
        </div>
        <Composer />
      </main>
      <PdfPanel />
    </div>
  );
}
