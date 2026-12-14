"use client";

import { Plus } from "lucide-react";
import { useRef } from "react";
import { Button } from "@/components/ui/button";
import { useStore, useT } from "@/lib/store";

/** A button that opens the file picker, and a drop target around anything passed as children. */
export function UploadButton({
  variant = "outline",
}: {
  variant?: "outline" | "default";
}) {
  const t = useT();
  const upload = useStore((s) => s.upload);
  const input = useRef<HTMLInputElement>(null);
  const guest = useStore((s) => s.me?.guest);
  if (guest) return null;
  return (
    <>
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        multiple
        hidden
        onChange={(event) => {
          void upload([...(event.target.files ?? [])]);
          event.target.value = ""; // so choosing the same file again still fires
        }}
      />
      <Button variant={variant} onClick={() => input.current?.click()}>
        <Plus aria-hidden /> {t("addPdf")}
      </Button>
    </>
  );
}

export function DropZone({ children }: { children: React.ReactNode }) {
  const upload = useStore((s) => s.upload);
  return (
    <div
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        void upload([...event.dataTransfer.files]);
      }}
    >
      {children}
    </div>
  );
}
