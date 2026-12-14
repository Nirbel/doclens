/** Every call to the DocLens API. The session lives in an httpOnly cookie, so each request
 * carries `credentials: "include"`. The browser never sees a password or a key after sign-in. */

import { readSse, type SseEvent } from "./sse";
import type { ChatSummary, DocMeta, Passage, Turn } from "./types";

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
  }
}

/** A full page load, so no state from the previous session stays in memory. */
export function goToLogin(): void {
  window.location.assign(new URL("/login", window.location.origin));
}

async function failure(response: Response): Promise<ApiError> {
  let detail = response.statusText;
  try {
    const body = await response.json();
    if (typeof body.detail === "string") detail = body.detail;
  } catch {
    // not JSON: keep the status text
  }
  const wait = Number(response.headers.get("Retry-After"));
  return new ApiError(response.status, detail, wait > 0 ? wait : null);
}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const response = await fetch(`${API_URL}${path}`, {
    credentials: "include",
    ...init,
  });
  if (response.ok) return response;
  const error = await failure(response);
  // A session that ended while the page was open sends the person back to sign in.
  if (
    error.status === 401 &&
    !path.startsWith("/auth/") &&
    typeof window !== "undefined"
  ) {
    goToLogin();
  }
  throw error;
}

const json = (body: unknown): RequestInit => ({
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export interface Me {
  auth: boolean;
  email?: string;
  guest?: boolean; // the example manual only, a few questions a day
}

export const api = {
  me: async (): Promise<Me> => (await call("/auth/me")).json(),
  login: async (email: string, password: string): Promise<Me> =>
    (
      await call("/auth/login", {
        method: "POST",
        ...json({ email, password }),
      })
    ).json(),
  guest: async (): Promise<Me> =>
    (await call("/auth/guest", { method: "POST" })).json(),
  health: async (): Promise<{ guest?: "on" | "off" }> =>
    (await call("/health")).json(),
  logout: async (): Promise<void> =>
    void (await call("/auth/logout", { method: "POST" })),

  documents: async (): Promise<DocMeta[]> => (await call("/documents")).json(),
  upload: async (files: File[]): Promise<DocMeta[]> => {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    return (await call("/documents", { method: "POST", body: form })).json();
  },
  deleteDocument: async (id: string): Promise<void> =>
    void (await call(`/documents/${id}`, { method: "DELETE" })),
  fileUrl: (id: string): string => `${API_URL}/documents/${id}/file`,

  chats: async (): Promise<ChatSummary[]> => (await call("/chats")).json(),
  chat: async (
    id: string,
  ): Promise<{ id: string; title: string; messages: Turn[] }> =>
    (await call(`/chats/${id}`)).json(),
  saveChat: async (
    id: string,
    title: string,
    messages: Turn[],
  ): Promise<void> =>
    void (await call(`/chats/${id}`, {
      method: "PUT",
      ...json({ title, messages }),
    })),
  deleteChat: async (id: string): Promise<void> =>
    void (await call(`/chats/${id}`, { method: "DELETE" })),

  similar: async (chunkId: string): Promise<Passage[]> =>
    (await call(`/similar?chunk_id=${chunkId}&k=4`)).json(),

  /** Streams the answer to a question. Aborting the signal makes the server stop the model call. */
  ask: async (
    body: {
      message_id: string;
      question: string;
      history: { question: string; answer: string }[];
      doc_ids?: string[];
    },
    onEvent: (event: SseEvent) => void,
    signal: AbortSignal,
  ): Promise<void> =>
    readSse(
      await call("/chat", { method: "POST", signal, ...json(body) }),
      onEvent,
    ),

  runEval: async (
    spec: unknown,
    onEvent: (event: SseEvent) => void,
  ): Promise<void> =>
    readSse(
      await call("/eval/run", { method: "POST", ...json(spec) }),
      onEvent,
    ),
};
