"use client";

import { FlaskConical, LogOut, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useStore, useT } from "@/lib/store";

export function Sidebar({ className }: { className?: string }) {
  const t = useT();
  const chats = useStore((s) => s.chats);
  const activeId = useStore((s) => s.activeId);
  const me = useStore((s) => s.me);
  const lang = useStore((s) => s.lang);
  const { newChat, openChat, removeChat, setLang, signOut } =
    useStore.getState();
  const [confirmId, setConfirmId] = useState<string | null>(null);

  return (
    <aside
      className={cn(
        "flex w-64 shrink-0 flex-col border-e bg-sidebar",
        className,
      )}
    >
      <div className="flex items-center gap-2 px-4 pt-4 pb-3 font-semibold">
        <span className="grid size-7 place-items-center rounded-md bg-primary text-sm text-primary-foreground">
          D
        </span>
        {t("appName")}
      </div>

      <div className="px-3">
        <Button
          className="w-full justify-start"
          variant="outline"
          onClick={newChat}
        >
          <Plus aria-hidden /> {t("newChat")}
        </Button>
      </div>

      {me?.guest ? (
        <p className="mt-4 flex-1 px-4 text-sm text-muted-foreground">
          {t("guestNote")}
        </p>
      ) : (
        <nav
          aria-label={t("chats")}
          className="mt-4 min-h-0 flex-1 overflow-y-auto px-2"
        >
          <p className="px-2 pb-1 text-xs tracking-wide text-muted-foreground uppercase">
            {t("chats")}
          </p>
          {chats.length === 0 && (
            <p className="px-2 py-2 text-sm text-muted-foreground">
              {t("noChats")}
            </p>
          )}
          <ul className="space-y-0.5">
            {chats.map((chat) =>
              confirmId === chat.id ? (
                <li
                  key={chat.id}
                  className="rounded-md border border-border-strong bg-card p-2 text-sm"
                >
                  <p className="mb-2">{t("confirmDelete")}</p>
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="destructive"
                      onClick={() => {
                        setConfirmId(null);
                        void removeChat(chat.id);
                      }}
                    >
                      {t("delete")}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setConfirmId(null)}
                    >
                      {t("cancel")}
                    </Button>
                  </div>
                </li>
              ) : (
                <li key={chat.id} className="group relative">
                  <button
                    type="button"
                    onClick={() => void openChat(chat.id)}
                    aria-current={chat.id === activeId ? "true" : undefined}
                    className={cn(
                      "w-full rounded-md px-2 py-1.5 pe-8 text-start text-sm hover:bg-card",
                      chat.id === activeId && "bg-card text-accent-text",
                    )}
                  >
                    <span dir="auto" className="block truncate">
                      {chat.title}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-label={`${t("deleteChat")}: ${chat.title}`}
                    onClick={() => setConfirmId(chat.id)}
                    className="absolute end-1 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 hover:text-destructive"
                  >
                    <Trash2 className="size-4" aria-hidden />
                  </button>
                </li>
              ),
            )}
          </ul>
        </nav>
      )}

      <div className="space-y-3 border-t p-3 text-sm">
        <div className="flex items-center justify-between">
          <div role="group" aria-label={t("language")} className="flex gap-1">
            {(["en", "he"] as const).map((code) => (
              <button
                key={code}
                type="button"
                aria-pressed={lang === code}
                onClick={() => setLang(code)}
                className={cn(
                  "rounded px-2 py-0.5 text-xs",
                  lang === code
                    ? "bg-card text-accent-text"
                    : "text-muted-foreground",
                )}
              >
                {code === "en" ? "EN" : "עב"}
              </button>
            ))}
          </div>
          {!me?.guest && (
            <Link
              href="/eval"
              className="flex items-center gap-1 text-muted-foreground hover:text-foreground"
            >
              <FlaskConical className="size-4" aria-hidden /> {t("evalPage")}
            </Link>
          )}
        </div>

        {me?.guest && (
          <div className="flex items-center justify-between gap-2">
            <span>{t("guestName")}</span>
            <Button size="sm" variant="outline" onClick={() => void signOut()}>
              {t("signIn")}
            </Button>
          </div>
        )}

        {me?.auth && !me.guest && (
          <div className="flex items-center gap-2">
            <span className="grid size-7 shrink-0 place-items-center rounded-full bg-cite text-xs text-cite-foreground uppercase">
              {me.email?.[0]}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate" title={me.email}>
                {me.email}
              </p>
              <p className="truncate text-xs text-muted-foreground">
                {t("chatsSaved")}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void signOut()}
              aria-label={t("signOut")}
              title={t("signOut")}
              className="rounded p-1 text-muted-foreground hover:text-foreground"
            >
              <LogOut className="size-4" aria-hidden />
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}
