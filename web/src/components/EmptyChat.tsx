"use client";

import { BookOpen, FileUp, MessageSquare, Quote } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { DropZone, UploadButton } from "@/components/UploadButton";
import { SAMPLE_NAME, useStore, useT } from "@/lib/store";

const EXAMPLE_QUESTIONS = [
  "exampleService",
  "exampleFilter",
  "exampleLamp",
] as const;

/** One click loads the shipped manual; once it is indexed, three questions it can answer. */
function Example() {
  const t = useT();
  const loaded = useStore((s) => s.docsLoaded);
  const sample = useStore((s) => s.docs.find((d) => d.name === SAMPLE_NAME));
  const loadExample = useStore((s) => s.loadExample);
  const ask = useStore((s) => s.ask);
  const guest = useStore((s) => s.me?.guest);
  const [loading, setLoading] = useState(false);

  if (!loaded) return null;
  if (!sample)
    return guest ? null : (
      <Button
        variant="ghost"
        disabled={loading}
        onClick={async () => {
          setLoading(true);
          await loadExample();
          setLoading(false);
        }}
      >
        <BookOpen aria-hidden /> {t("tryExample")}
      </Button>
    );
  if (sample.status !== "ready") return null;
  return (
    <ul className="flex flex-col items-center gap-2">
      {EXAMPLE_QUESTIONS.map((key) => (
        <li key={key}>
          <Button
            variant="outline"
            className="h-auto py-2 whitespace-normal"
            onClick={() => void ask(t(key))}
          >
            {t(key)}
          </Button>
        </li>
      ))}
    </ul>
  );
}

/** A new chat: say what DocLens does, and ask for a PDF if there is none yet. */
export function EmptyChat() {
  const t = useT();
  const hasDocs = useStore((s) => s.docs.length > 0);
  const guest = useStore((s) => s.me?.guest);
  const steps = [
    ...(guest ? [] : [{ icon: FileUp, text: t("step1") }]),
    { icon: MessageSquare, text: t("step2") },
    { icon: Quote, text: t("step3") },
  ];
  return (
    <div className="mx-auto flex max-w-xl flex-col items-center gap-6 px-4 pt-[12vh] text-center">
      <div>
        <h1 className="text-3xl font-semibold text-balance">{t("tagline")}</h1>
        <p className="mt-2 text-muted-foreground">{t("taglineSub")}</p>
        {guest && <p className="mt-2 text-sm">{t("guestIntro")}</p>}
      </div>
      {!hasDocs && !guest && (
        <DropZone>
          <div className="flex w-full flex-col items-center gap-3 rounded-2xl border border-dashed border-border-strong bg-card px-10 py-8">
            <p className="font-medium">{t("dropTitle")}</p>
            <p className="text-sm text-muted-foreground">{t("dropSub")}</p>
            <UploadButton variant="default" />
          </div>
        </DropZone>
      )}
      <Example />
      <ol className="flex flex-wrap justify-center gap-x-6 gap-y-2 text-sm text-muted-foreground">
        {steps.map(({ icon: Icon, text }, i) => (
          <li key={text} className="flex items-center gap-2">
            <span className="grid size-6 place-items-center rounded-full bg-card text-xs">
              {i + 1}
            </span>
            <Icon className="size-4" aria-hidden /> {text}
          </li>
        ))}
      </ol>
    </div>
  );
}
