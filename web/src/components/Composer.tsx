"use client";

import { ArrowUp, Square } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useStore, useT } from "@/lib/store";

export function Composer() {
  const t = useT();
  const docs = useStore((s) => s.docs);
  const busy = useStore((s) => s.busy);
  const guest = useStore((s) => s.me?.guest);
  const { ask, stop } = useStore.getState();
  const [text, setText] = useState("");

  const anyReady = docs.some((d) => d.status === "ready");
  const indexing = docs.some((d) =>
    ["queued", "extracting", "embedding"].includes(d.status),
  );
  const hint = anyReady
    ? t("placeholder")
    : indexing || guest
      ? t("waitIndexing")
      : t("needDocs");

  const send = () => {
    const question = text.trim();
    if (!question || busy || !anyReady) return;
    setText("");
    void ask(question);
  };

  return (
    <form
      className="mx-auto flex w-full max-w-3xl items-end gap-2 px-4 pt-2 pb-4"
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          // Enter sends, Shift+Enter adds a line. isComposing keeps IME input from sending early.
          if (
            event.key === "Enter" &&
            !event.shiftKey &&
            !event.nativeEvent.isComposing
          ) {
            event.preventDefault();
            send();
          }
        }}
        dir="auto"
        rows={2}
        maxLength={1000}
        disabled={!anyReady}
        placeholder={hint}
        aria-label={hint}
        className="min-h-12 flex-1 resize-none rounded-xl border border-border-strong bg-card px-3 py-2.5 text-base outline-none placeholder:text-muted-foreground focus-visible:border-accent-text disabled:opacity-60"
      />
      {busy ? (
        <Button
          type="button"
          size="icon-lg"
          variant="outline"
          onClick={stop}
          aria-label={t("stop")}
        >
          <Square aria-hidden />
        </Button>
      ) : (
        <Button
          type="submit"
          size="icon-lg"
          disabled={!anyReady || text.trim() === ""}
          aria-label={t("ask")}
        >
          <ArrowUp aria-hidden />
        </Button>
      )}
    </form>
  );
}
