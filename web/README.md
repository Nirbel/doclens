# DocLens web

Next.js 16 (App Router), TypeScript strict, Tailwind 4, shadcn/ui parts, lucide icons, react-pdf,
zustand. Dark only. English and Hebrew, with right-to-left layout through logical CSS (`ps-`, `end-`).
The layout is chat first, history on the side, and the PDF sliding in next to the answer.

## Run

From the project root, `./run.sh` starts the API on 8000 and this app on 3000. The API address is
`NEXT_PUBLIC_API_URL` (default `http://localhost:8000`). The API must allow this origin (`WEB_ORIGIN`).
If `AUTH_EMAIL` and `AUTH_PASSWORD` are set in `.env.local` the app asks for them; with none set there is no login.

## Read in this order

| File | Role |
|---|---|
| `src/lib/api.ts` | every call to the API; the session is a cookie, so `credentials: "include"` |
| `src/lib/sse.ts` | server-sent events over `fetch` (chat and eval are POSTs) |
| `src/lib/turn.ts` | folds events into an answer; the confidence rule; history for the next request |
| `src/lib/store.ts` | all state and actions (zustand) |
| `src/lib/i18n.ts` | English and Hebrew text; `he` is typed against `en` |
| `src/components/` | `AppShell`, `Sidebar`, `DocBar`, `TurnView`, `AnswerDetails`, `PdfPanel`, ... |
| `src/app/` | `/` workspace, `/login`, `/eval` |

## Confidence

Shown as High, Medium or None. It comes only from the quote checks, never from the model rating
itself: High means every claim has its quote word for word in the document, Medium means a quote
matched approximately or a claim was dropped, None means nothing could be backed (no answer).
The retrieval score is shown next to it as "for reference only".

## Tests

```bash
pnpm exec vitest run        # unit and component tests
pnpm exec playwright test   # end to end, against api/scripts/fake_server.py (no keys needed)
```

The end-to-end tests use the Chrome installed on the machine and run axe on the sign-in page, the
workspace and the abstain state. `e2e/fixtures/manual.pdf` was made with `api/tests/pdfs.py`.

## Known limits

- No light theme: the tokens are in `src/app/globals.css`, a second set would add it.
- A chat keeps its quotes even if its document is deleted, but the page can only be shown while the PDF is in the library (re-uploading the same file restores it).
- The session cookie and the history files assume one host and one disk; see `shortcut:` in `api/app/auth.py`.
- `cacheComponents` and partial prefetching, on in the scaffold, are off: nothing here is prerendered.
