# Architecture

DocLens answers questions about your PDFs and shows the receipt: every answer carries a quote that
was found, word for word, in the document, highlighted on the page. When no quote can be found, it
says so instead of guessing.

This page explains how it is built and why. For setup, see the [README](README.md).

## The big picture

```mermaid
flowchart LR
    subgraph Browser
        UI["Web app<br/>Next.js, React"]
    end
    subgraph API["API (FastAPI, async)"]
        R[Routes]
        ING[Ingest]
        RET[Retrieve]
        ANS[Answer + verify]
    end
    FS[("Files<br/>PDFs, chats")]
    Q[("Qdrant<br/>vectors + text")]
    G[Gemini<br/>embeddings]
    L[Groq / Gemini / OpenRouter<br/>chat model]
    V[Gemini / Groq / OpenRouter<br/>picture reading]

    UI -- "HTTP + SSE" --> R
    R --> ING --> G
    ING --> V
    ING --> Q
    ING --> FS
    R --> RET --> G
    RET --> Q
    R --> ANS --> L
    ANS --> RET
    R --> FS
```

| Part | What it does | Where |
|---|---|---|
| Web app | Upload, chat, history, PDF viewer with highlights, eval page | `web/` |
| API | Everything below, one Python process | `api/app/` |
| Qdrant | Stores every passage: its vectors, its text and where it came from | embedded in `data/qdrant`, or a server |
| Gemini | Turns text into embedding vectors (`gemini-embedding-001`) | external |
| Groq, Gemini, OpenRouter | The chat model that drafts answers (tried in order) | external |
| Gemini, Groq, OpenRouter | Read pages with drawings and photos, at upload | external |
| Files | The original PDFs, chat history, the daily token counter | `data/` |

There is no LangChain or LlamaIndex. Each layer is a small module you can read in one sitting.

## Adding a document

```mermaid
flowchart LR
    A[Upload PDF] --> B[Check it is a PDF<br/>size and page limits]
    B --> C[Extract text<br/>pdfium, separate process]
    C --> D[Split into passages<br/>about 250 tokens]
    D --> E[Embed with Gemini]
    E --> F[Upsert into Qdrant]
    F --> G[Ready]
```

1. **Validate.** The file must start like a PDF and be within the size and page limits. The stored
   name is a random id, never the uploaded file name.
2. **Extract.** pdfium reads the text of each page. It runs in a child process with a timeout:
   pdfium is not thread-safe and a malformed PDF can crash it, so a bad file costs one request, not
   the server. Pages with no text (scans) are reported, not guessed at: there is no OCR.
   **Read the pictures.** A page holds a picture if it has a raster image covering at least 4% of
   it, or 500 or more vector path objects (a table has a few dozen, a technical drawing thousands).
   Those pages are rendered to an image and a vision model (by default Gemini, the same key and the
   same OpenAI-compatible endpoint as the chat backup) writes down what the pictures show: parts,
   letters, labels, and what the page text's letters refer to. The page text is given to the model
   for context. The description becomes ordinary passages marked `kind="picture"`, embedded with
   the same text model, so retrieval does not change and no re-index of old data is needed. It
   runs alongside the text embedding, two pages at a time, starting at most `VISION_RPM` pages a
   minute (12, under the free limit of 15). A rate limit is waited out using the delay Google
   sends. A page the model cannot read goes to the backups, Groq and then OpenRouter, for each key
   that is set (`PictureReaderChain`). A model that reports a spent daily quota, or is still limited
   after five waits, is put aside for 10 minutes. A page no model could read is logged with the
   reason, reported in the document's warnings, and the rest still indexes. Three such pages in a
   row stop the reading (with no backup configured, a spent daily quota stops it at once).
3. **Chunk.** Passages break on paragraph boundaries, about 900 characters with 15% overlap. Each
   keeps its page number and its character offsets in the raw page text. The offsets are never
   adjusted, because they are what lets the viewer find the quote on the page later.
4. **Embed.** Passages go to Gemini in batches of 32 as documents. A rate-limit reply (HTTP 429)
   is retried after the delay Google asks for. If the number of vectors returned differs from the
   number of passages, ingest stops: one silently dropped vector would shift every later passage
   onto the wrong text.
5. **Store.** Each passage becomes one Qdrant point with three vectors and a payload (see below).
   The point id is derived from document, page and position, so re-running ingest never duplicates.

Progress is reported while this runs. A server restart during ingest marks that document failed
instead of leaving a half-built index that could be searched.

## Asking a question

```mermaid
sequenceDiagram
    participant U as Web app
    participant A as API
    participant Q as Qdrant
    participant M as Chat model
    U->>A: question + last turns (POST /chat, streamed)
    A->>M: rewrite as a standalone question (follow-ups only)
    A->>Q: hybrid search under the user's filter
    Q-->>A: top passages with per-leg ranks
    A->>M: draft claims, each with a quote
    opt the answer points at another section ("see ...")
        A->>Q: look that section up
        A->>M: draft again with it
    end
    A->>A: check every quote against its passage
    A->>A: find the quote's rectangles on the page
    A-->>U: stage, retrieval, claim, done / abstain (events)
```

1. **Rewrite.** A follow-up such as "and the second one?" becomes a standalone question using the
   last few turns. The server keeps no conversation state: the browser sends the recent turns.
2. **Hybrid search.** One Qdrant query runs three searches over the same filter and fuses them
   with weighted reciprocal-rank fusion:
   - `dense`: the Gemini embedding. Meaning, and the only leg that works across languages, so a
     Hebrew question finds an English passage.
   - `words`: sparse vector of whole words. Exact terms, names, part numbers.
   - `grams`: sparse vector of character trigrams. Survives Hebrew prefixes and word endings.

   Dense counts double (weights 2 : 1 : 1), so the two lexical legs cannot outvote the one that
   understands language. The filter limits the search to the caller's library and, optionally, to
   the documents switched on in the UI.
3. **Draft.** The model gets the passages, numbered, and is told to treat them as data, not
   instructions. The best two pages are sent whole and in reading order, because chunking cuts
   table rows and numbered steps in two and a model that sees half a row cannot tell which
   problem its remedy belongs to. The other hits follow as passages, and the lot is cut to about
   9,000 characters. It returns JSON: `answerable`, a list of claims (each with the passage it used
   and an exact quote), and `lookup`. One retry if the JSON is unusable.
   The prompt also asks the model to use a table row only when its problem is the one asked about,
   and to give a procedure's steps one claim per step.
   <br>**Follow a pointer.** Manuals answer "replace it (see "Replacing the heating coils")". If the
   draft names such a section in `lookup`, or its claims carry a quoted `see "..."` pointer, the API
   looks it up, unless a heading with that title is already among the sources. The search is wide
   (16 hits) because most hits only mention the title: the contents, the index, other pages that say
   "see ...". Hits are ranked heading first, then contents entry, then mere mention, and from each
   of up to three pages only the hit and the passages after it are taken, so a long contents page
   cannot crowd out the section. The second draft gets the pages the first draft cited plus the new
   section and nothing else, because extra table rows invite an answer from a similar row. If that
   second call fails or is unusable, the first draft's answer is used. One round only. It costs a
   second model call, shown as "Section lookup" under *Tools used*.
4. **Verify.** Mechanical, no model involved. The quote must appear in the passage it cites, after
   both are normalised the same way (case, smart quotes, line breaks, ligatures), or match at 90%
   or more by edit distance. Either way, every number, part code and negation in the quote must be
   the same as in the words of the page it matched. A claim whose quote fails is dropped.
5. **Locate.** pdfium reports where every character sits on the page; characters on one line are
   merged into a rectangle, expressed as fractions of the page so the viewer can scale it.
6. **Answer or abstain.** If at least one claim survives, the answer streams out. If none does, the
   result is an *abstain* with a reason: `not_in_documents` (the model says the sources lack the
   answer), `no_verified_claim` (every quote failed the check), or `nothing_relevant` (reserved
   for the similarity gate below). The abstain card links to the pages that came closest.

### What "verified" means

The check proves the quote exists in the document and says exactly where. It does **not** prove the
quote supports the claim written next to it. A quote cut short can also leave out what reverses
it: "open the cover" is inside "do not open the cover". The interface therefore says "quote found in the
document", never "claim verified", and leaves that last judgement to the reader, who can click
through to the highlighted page.

For the same reason "High" does not mean the answer came from the right table row. Text extraction
loses a table's columns, so DocLens shows the model whole pages and asks it to match the problem,
but a wrong row with a real quote still passes the check.

**Confidence** is derived from the quote checks, never from the model rating itself:

| Level | Rule |
|---|---|
| High | every claim's quote matched exactly and none were dropped |
| Medium | a quote matched only approximately, or some claims were dropped |
| None | no claim survived (an abstain) |

The raw similarity of the best passage is shown next to it as "for reference only".

### The abstain gate

A cosine floor on the best dense hit can stop a question before the model is called. Fused scores
cannot be used for this, because they come from ranks, not similarity, so the gate runs a separate
dense query. The floor is **off by default**, and `/health` reports it as `uncalibrated`.

It was measured once, on the sample manual (cosine of the best passage):

| Questions | Cosine |
|---|---|
| Off topic (3) | 0.49 to 0.55 |
| Real but short or general ("Is it safe?", "summarise this") (9) | 0.60 to 0.70 |
| Answerable, specific (14) | 0.64 to 0.79 |
| About the subject but not answered in the document (3) | 0.58 to 0.68 |

A floor near 0.57 would only stop off-topic questions, which the model already declines, and the
margin to real questions is about 0.03 on a single small document. A wrong refusal costs more than
one saved model call. Set `DENSE_GATE_FLOOR` after measuring your own documents with `/eval`.

## What is stored, and where

Everything lives under `data/` (or the folder in `DATA_DIR`). **Documents are kept until you delete
them**, so you can come back and ask later. Set `DOC_TTL_MINUTES` to make documents expire instead,
which suits a public demo that should not hold strangers' files.

```
data/
  docs/<id>/file.pdf, meta.json   the original PDF and its status
  qdrant/                         the vector index (embedded mode)
  chats/<id>.json                 one file per saved chat
  tokens.json                     today's embedding-token count
  guests.json                     today's count of guest questions
```

A Qdrant point holds:

| Field | Purpose |
|---|---|
| vectors `dense`, `words`, `grams` | the three searches above |
| `workspace_id`, `doc_id` | multi-tenancy by filter: one collection serves everyone |
| `page`, `char_start`, `char_end` | where the passage is, for highlights |
| `text`, `doc_name` | the passage itself, so a hit needs no second lookup |
| `expires_at` | only set when a lifetime is configured; a sweeper deletes by range filter |

The collection name includes the model and size (`doclens_gemini-embedding-001_768`), so vectors
from different models can never mix. Changing the embedding model starts a new collection.

## Languages

English and Hebrew are supported; other scripts pass through unchanged.

- Dense embeddings carry the multilingual part.
- The sparse legs use no stopword lists and no language detection, so they work on any script.
  Whole words alone break on Hebrew, which attaches prefixes to words, hence the trigram leg.
- One `normalize` function is shared by chunking, sparse indexing and quote verification, so a
  quote is checked exactly the way its source was indexed.
- pdfium returns right-to-left text in reading order, so Hebrew arrives readable.
- The interface is translated (English, Hebrew) and switches to right-to-left through CSS logical
  properties.

## Safety and limits

| Concern | Measure |
|---|---|
| Quota | A daily embedding-token budget stops uploads (not questions) once spent; it survives restarts |
| Flooding | Token-bucket rate limit per client IP and per workspace, with `429` and `Retry-After` |
| Slow or crashing PDFs | Extraction and highlight lookup run in a child process with a timeout |
| Repeated requests | A request carries a `message_id`; replays return the first result without paying again |
| Uploads | Magic-byte check, size and page limits, random stored names, ids validated before touching a path |
| Prompt injection | Passages are marked as data in the prompt; claims are only shown if their quote is really in the document |
| Secrets | API keys are read by the server only; `/health` lists which are missing, never their values |
| Login | Optional. Email and password from the environment, a signed `httpOnly` cookie, rate-limited attempts |
| Guests | Optional. A short allow-list of routes, so a new route starts closed; their own library with only the example manual, whatever the browser sends; a daily cap per address and in total |

## Evaluation

`POST /eval/run`, the `/eval` page and `uv run python -m scripts.run_eval` all use the same code. The input is a JSON file of questions with expected
documents and pages; the output is a JSON report.

```json
{ "id": "q1", "question": "How often is the filter inspected?", "language": "en",
  "expect": { "answerable": true, "doc": "manual.pdf", "pages": [3] } }
```

Retrieval mode never calls the chat model and reports hit@k and MRR per language, plus the dense
scores of answerable versus unanswerable questions, which is the data needed to choose the abstain
floor. Full mode also runs the answer and reports quote validity. Abstain precision and recall are
reported only once a floor is configured; until then they are `null`, not zero.

## The web app

Next.js (App Router) and React, TypeScript in strict mode, Tailwind 4 with a few shadcn/ui
components, Lucide icons, zustand for state, react-pdf for the viewer.

- The chat is a `POST`, so the stream is read with `fetch` and a small server-sent-event parser
  rather than `EventSource`.
- Document status is polled (every second while indexing, slowly otherwise).
- Highlights are absolutely positioned boxes in percent over the rendered page.
- Chat history is saved by the server as JSON, so it survives reloads and devices.
- Dark theme only.

## Decisions worth knowing

| Choice | Why |
|---|---|
| No LangChain or LlamaIndex | The flow is linear; plain async functions are shorter to read and to test |
| Qdrant, embedded by default | Hybrid search with sparse vectors, filters and "similar passages" in one engine; embedded mode needs no server, and `QDRANT_URL` switches to one |
| Gemini embeddings at 768 dimensions | Multilingual, free tier, no local model. The model returns 3072 numbers; the first 768 are kept (Google documents this truncation as losing little) and re-normalised |
| `gemini-embedding-001`, not `-2` | `-001` has separate document and query task types and embeds each text on its own |
| Chat provider chain | Groq, then Gemini (`gemini-3.1-flash-lite`, the same key that embeds), then OpenRouter. Each is tried once, in order, so a rate limit hands over to the next at once. Only if all fail does it wait (the shortest wait a provider asked for, up to 30 s) and go round again, 3 rounds at most |
| Picture reader chain | Gemini, then Groq, then OpenRouter. Free quotas are small and separate, so asking the next model keeps a long document readable. The backups are only asked for pages Gemini could not read |
| Whole pages as context | Chunks are for finding, pages are for reading: a table row or a numbered procedure is often split across two chunks |
| Stateless chat endpoint | The browser sends recent turns, so the API needs no session store |
| Single worker | The rate limiter, replay cache and embedded Qdrant are per process |

## Known limits

- Scanned pages have no text and are skipped (no OCR).
- Pictures are read once, at upload, by a vision model, so a description can be wrong or
  incomplete. The quote check proves the quote is in the description, not that the description is
  right. Such a claim is tagged "from a picture", has no highlight (there is no text on the page
  to mark), and the cited page opens so the reader can look at the drawing. A document uploaded
  before this existed has no descriptions: upload it again. At most 120 picture pages per document
  are read (`VISION_MAX_PAGES`). Reading is slow on a free key: every picture page is one model call.
- The page image goes to Google with the Gemini key, and to Groq, or to OpenRouter and NVIDIA, when
  a backup reads it. Free tiers may use it to train or improve models. Set `READ_PICTURES=false` to
  turn the step off.
- Tables lose their columns when text is extracted, so rows run together. Whole pages and the
  prompt reduce wrong-row answers; they do not remove them.
- Pointers are followed one level deep, and only when the title is quoted (`see "..."`). "See the
  operating guide" outside the PDF cannot be followed.
- On Groq's free tier gpt-oss-120b allows 8,000 tokens a minute. A question sends about 3,000, and a
  lookup makes a second call, so a second question within the minute goes to the Gemini backup
  instead of waiting. Without a backup key it waits out the limit (up to 30 s).
- On Gemini's free tier embedding is rate-limited to roughly 100 passages a minute (measured), so a
  160-page document takes about 3 minutes to index. The client waits out each 429 using the delay Google
  returns, and a daily limit may also apply.
- Highlights are not drawn on rotated pages; the viewer still jumps to the page.
- The rate limiter, replay cache and login limiter are in memory, so one process only.
- Embedded Qdrant locks its folder: run one API process, and do not run the eval CLI while the
  server is up (the `/eval` page works).
- The login is an email and password set in the environment, not a user system. The cookie is
  `Secure` over HTTPS.
- The abstain gate is off (see above), and Langfuse tracing is an interface that is not wired up yet.
- On Gemini's free tier, Google may use submitted content to improve its products. Use a billing-enabled
  key for documents that must stay private.

## Repository layout

```
api/app/        main, routes, auth, chats, docs, ingest, embed, sparse, vectordb,
                retrieve, llm, answer, verify, locate, evaluate, limits, tracing, text
api/tests/      pytest, with a fake embedder and in-memory Qdrant (no keys needed)
api/scripts/    smoke_services, run_eval, fake_server (used by the end-to-end tests)
web/src/        app (pages), components, lib (api, store, i18n, turn logic)
web/e2e/        Playwright tests, run against the fake server
eval/           example cases file
run.sh          start API and web together
verify.sh       every check in one command
```
