"use client";

/** All app state in one zustand store: who is signed in, the chat list, the open chat, the
 * documents, and the PDF viewer. Components read from it and call its actions. */

import { create } from "zustand";
import { api, ApiError, goToLogin, type Me } from "./api";
import { DIRECTION, translate, type Lang } from "./i18n";
import { applyEvent, buildHistory, chatTitle, newTurn } from "./turn";
import type { ChatSummary, DocMeta, Rect, Turn } from "./types";

export interface Viewer {
  key: number; // changes on every open, so the panel starts fresh on the new page
  docId: string;
  docName: string;
  page: number;
  rects: Rect[];
}

interface State {
  lang: Lang;
  me: Me | null;
  chats: ChatSummary[];
  activeId: string | null;
  turns: Turn[];
  docs: DocMeta[];
  docsLoaded: boolean;
  off: string[]; // documents switched off for searching
  viewer: Viewer | null;
  uploadError: string | null;
  busy: boolean;

  start: () => Promise<boolean>;
  setLang: (lang: Lang) => void;
  signOut: () => Promise<void>;
  refreshDocs: () => Promise<void>;
  upload: (files: File[]) => Promise<void>;
  loadExample: () => Promise<void>;
  removeDoc: (id: string) => Promise<void>;
  toggleDoc: (id: string) => void;
  newChat: () => void;
  openChat: (id: string) => Promise<void>;
  removeChat: (id: string) => Promise<void>;
  ask: (question: string) => Promise<void>;
  stop: () => void;
  openViewer: (viewer: Omit<Viewer, "key">) => void;
  closeViewer: () => void;
}

const LANG_KEY = "doclens-lang";
let running: AbortController | null = null;
let viewerOpens = 0;

// crypto.randomUUID needs HTTPS or localhost; a server reached by IP over HTTP has neither.
export const newChatId = (): string =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");

/** The manual shipped in public/samples, for trying DocLens without a PDF of your own. */
export const SAMPLE_NAME = "dc20-compressor-manual.pdf";

export function savedLang(): Lang {
  const stored =
    typeof window === "undefined"
      ? null
      : window.localStorage.getItem(LANG_KEY);
  return stored === "he" ? "he" : "en";
}

export function applyLang(lang: Lang): void {
  document.documentElement.lang = lang;
  document.documentElement.dir = DIRECTION[lang];
}

export const useStore = create<State>((set, get) => {
  const failure = (error: unknown): string =>
    error instanceof ApiError ? error.message : (error as Error).message;

  const refreshChats = async () =>
    set({ chats: await api.chats().catch(() => get().chats) });

  /** Finished turns are saved after every answer, so a reload or another device finds them. */
  const persist = async (chatId: string) => {
    if (get().me?.guest) return; // a guest's chat lives only in this page
    const saved = get().turns.filter(
      (t) => t.status === "done" || t.status === "abstain",
    );
    if (saved.length === 0) return;
    await api
      .saveChat(chatId, chatTitle(saved[0].question), saved)
      .catch(() => undefined);
    await refreshChats();
  };

  return {
    lang: "en",
    me: null,
    chats: [],
    activeId: null,
    turns: [],
    docs: [],
    docsLoaded: false,
    off: [],
    viewer: null,
    uploadError: null,
    busy: false,

    /** Loads the account, the chat list and the documents. False means: sign in first. */
    start: async () => {
      try {
        const me = await api.me();
        set({ me, lang: savedLang() });
        applyLang(get().lang);
        await Promise.all([
          me.guest ? undefined : refreshChats(),
          get().refreshDocs(),
        ]);
        return true;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return false;
        throw error;
      }
    },

    setLang: (lang) => {
      window.localStorage.setItem(LANG_KEY, lang);
      applyLang(lang);
      set({ lang });
    },

    signOut: async () => {
      await api.logout();
      goToLogin();
    },

    refreshDocs: async () => {
      try {
        set({ docs: await api.documents(), docsLoaded: true });
      } catch {
        // a missed poll is harmless; the next one catches up
      }
    },

    upload: async (files) => {
      const pdfs = files.filter(
        (f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name),
      );
      if (pdfs.length === 0) {
        set({ uploadError: translate(get().lang, "onlyPdf") });
        return;
      }
      set({ uploadError: null });
      try {
        await api.upload(pdfs);
      } catch (error) {
        set({
          uploadError: translate(get().lang, "uploadFailed", {
            message: failure(error),
          }),
        });
      }
      await get().refreshDocs();
    },

    loadExample: async () => {
      try {
        const response = await fetch(`/samples/${SAMPLE_NAME}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const bytes = await response.arrayBuffer();
        await get().upload([
          new File([bytes], SAMPLE_NAME, { type: "application/pdf" }),
        ]);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        set({
          uploadError: translate(get().lang, "uploadFailed", { message }),
        });
      }
    },

    removeDoc: async (id) => {
      await api.deleteDocument(id).catch(() => undefined);
      set((s) => ({ off: s.off.filter((x) => x !== id) }));
      await get().refreshDocs();
    },

    toggleDoc: (id) =>
      set((s) => ({
        off: s.off.includes(id)
          ? s.off.filter((x) => x !== id)
          : [...s.off, id],
      })),

    newChat: () => {
      get().stop();
      set({ activeId: null, turns: [], viewer: null });
    },

    openChat: async (id) => {
      get().stop();
      const chat = await api.chat(id);
      set({ activeId: id, turns: chat.messages, viewer: null });
    },

    removeChat: async (id) => {
      await api.deleteChat(id);
      if (get().activeId === id) get().newChat();
      await refreshChats();
    },

    ask: async (question) => {
      const { busy, turns, docs, off } = get();
      if (busy) return;
      const chatId = get().activeId ?? newChatId();
      const turn = newTurn(newChatId(), question);
      const ready = docs.filter((d) => d.status === "ready");
      const chosen = ready.filter((d) => !off.includes(d.doc_id));
      const controller = new AbortController();
      running = controller;
      set({ activeId: chatId, turns: [...turns, turn], busy: true });

      const update = (change: (t: Turn) => Turn) =>
        set((s) =>
          s.activeId === chatId
            ? { turns: s.turns.map((t) => (t.id === turn.id ? change(t) : t)) }
            : {},
        );

      try {
        await api.ask(
          {
            message_id: turn.id,
            question,
            history: buildHistory(turns),
            doc_ids:
              chosen.length < ready.length
                ? chosen.map((d) => d.doc_id)
                : undefined,
          },
          (event) => update((t) => applyEvent(t, event.name, event.data)),
          controller.signal,
        );
        // A stream that ends without an answer or an error means the connection was cut.
        update((t) =>
          t.status === "streaming"
            ? applyEvent(t, "error", {
                message: translate(get().lang, "serverUnreachable"),
              })
            : t,
        );
      } catch (error) {
        if (controller.signal.aborted) {
          set((s) => ({ turns: s.turns.filter((t) => t.id !== turn.id) }));
        } else {
          // The server sends a code for the guests' daily cap, so it can be said in Hebrew too.
          const message = failure(error);
          update((t) =>
            applyEvent(t, "error", {
              message:
                message === "guest_limit"
                  ? translate(get().lang, "guestLimit")
                  : message,
            }),
          );
        }
      } finally {
        if (running === controller) running = null;
        set({ busy: false });
      }
      if (!controller.signal.aborted) await persist(chatId);
    },

    stop: () => {
      running?.abort();
      running = null;
      set({ busy: false });
    },

    openViewer: (viewer) => set({ viewer: { ...viewer, key: ++viewerOpens } }),
    closeViewer: () => set({ viewer: null }),
  };
});

/** Translation function bound to the current language. */
export function useT(): (
  key: Parameters<typeof translate>[1],
  values?: Record<string, string | number>,
) => string {
  const lang = useStore((s) => s.lang);
  return (key, values) => translate(lang, key, values);
}
