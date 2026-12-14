# DocLens

**Ask any PDF, with receipts.**

Upload PDFs, ask questions in English or Hebrew, and get answers where every claim comes with a
quote that was checked against the document and is highlighted on the page. If the documents do
not contain the answer, DocLens says so instead of guessing.

![DocLens answering questions about the sample manual: a cited answer, the quote highlighted on the page, an answer read from a drawing, the search Inspector, a question it declines, and the Hebrew interface](docs/media/demo.gif)

A real run on the sample manual, with indexing shown at 6x speed.
**[Watch the 40-second tour](docs/media/doclens-what-it-does.mp4)** (narrated, with music).

**Live instance:** <https://doclens.duckdns.org>. It is private and asks for a sign-in. To try DocLens
yourself, follow [Quick start](#quick-start) and press **Try the example manual**.

- **Quotes are checked, not trusted.** The model drafts an answer with a quote per claim; plain code
  then confirms each quote really appears in the cited passage and drops any that do not.
- **Hybrid search on Qdrant.** Meaning (Gemini embeddings) and exact words (two sparse vectors) are
  searched together and fused, with filters per library and per document.
- **English and Hebrew**, including a Hebrew question that finds an English passage, and a
  right-to-left interface.
- **Your library is kept.** Documents, their search index and your chats stay on disk until you
  delete them, so you can come back and ask later.
- **See how an answer was made.** Each answer shows its confidence, the steps that ran and how long
  they took, and an Inspector with what the search returned.
- **Measure it.** Run a JSON file of questions from the command line or the `/eval` page and get
  a JSON report.

## How it works

[![Watch: the DocLens architecture, a narrated walk-through](docs/media/architecture-poster.jpg)](docs/media/doclens-how-it-works.mp4)

**[Watch the architecture walk-through](docs/media/doclens-how-it-works.mp4)** (75 seconds, narrated, with captions): how each part works and why it was chosen.

```mermaid
flowchart LR
    PDF[PDF] --> X["Read each page:<br/>text and pictures"]
    X --> Q[("Qdrant<br/>passages and vectors")]
    U[Question] --> H["Hybrid search:<br/>meaning, words, letters"]
    Q --> H
    H --> D["Model drafts claims,<br/>each with a quote"]
    D --> V{"Is the quote<br/>really there?"}
    V -- yes --> A["Answer, quote<br/>highlighted on the page"]
    V -- "no claim survives" --> N["Not found in<br/>your documents"]
```

| Part | Used for |
|---|---|
| Next.js, React | Web app, PDF viewer with highlights |
| FastAPI (Python, async) | Ingest, retrieval, answering and the quote check, with no LangChain |
| Qdrant | One dense and two sparse vectors per passage, fused in one query |
| Gemini | Embeddings, and reading pictures first |
| Groq, then Gemini, then OpenRouter | Drafting answers |

Every part, and why it is built this way: [ARCHITECTURE.md](ARCHITECTURE.md).

## Quick start

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 22+ with
[pnpm](https://pnpm.io/), and two free API keys:

- **Gemini**, for embeddings: <https://aistudio.google.com/apikey>
- **Groq**, for the chat model and as the second picture reader: <https://console.groq.com/keys>. The Gemini key above also answers as the backup when Groq is rate-limited.

```bash
cp .env.example .env.local     # then fill in GEMINI_API_KEY and GROQ_API_KEY
(cd api && uv sync)            # Python dependencies
(cd web && pnpm install)       # web dependencies
./run.sh                       # API on :8000, web app on :3000
```

Open <http://localhost:3000>, upload a PDF and ask a question.

Check that the keys work before you start:

```bash
cd api && uv run python -m scripts.smoke_services
```

Port 8000 or 3000 already in use? `API_PORT=8010 WEB_PORT=3001 ./run.sh`.

### With Docker

```bash
cp .env.example .env.local     # keys, and AUTH_EMAIL / AUTH_PASSWORD
docker compose up -d --build   # web app on :3000, API on :8000
```

Your documents, vectors and chats are kept in `./data`. Set `API_PORT` or `WEB_PORT` if the default
ports are taken.

## Try it with the sample

Press **Try the example manual** on an empty chat. It loads
[a 10-page manual](web/public/samples/dc20-compressor-manual.pdf) for a compressor that does not
exist and offers three questions. You can also ask, for example:

- *How often should the intake filter element be replaced?*
- *Which letter marks the intake filter in the air circuit drawing?* The answer is only drawn, so
  this uses picture reading.
- *How loud is the compressor?* The manual does not say, so DocLens should decline.

Then load [eval/cases.example.json](eval/cases.example.json) on the `/eval` page: 20 questions, 6 of
them unanswerable and 5 in Hebrew, against an English document. Measured in December 2026 with
Gemini embeddings and Groq chat (Gemini as backup):

| Measure | Result |
|---|---|
| Right page among the top 8 passages | 14 of 14 |
| Right page ranked first | 13 of 14 (MRR 0.96) |
| Answers citing the right page (`"mode": "full"`) | 14 of 14 |
| Unanswerable questions declined (`"mode": "full"`) | 6 of 6 |

This is a smoke test, not a benchmark. The sample is only 12 passages, so finding the right one in
the top 8 is easy, and every combination of search legs scores the same. To rebuild the PDF, run
`uv run python -m scripts.make_sample` in `api/`.

## Using it

- **Ask:** type a question. Click a citation to open the PDF at the highlighted quote.
- **Choose documents:** the chips above the chat switch individual documents on or off for a question.
- **History:** every chat is saved in the sidebar. Delete one with the trash icon, start another with *New chat*.
- **Evaluate:** on the `/eval` page, paste or upload a cases file. The same thing from the command line:

  ```bash
  cd api && uv run python -m scripts.run_eval ../eval/cases.example.json --out ../eval/report.json
  ```

  The format is in [eval/cases.example.json](eval/cases.example.json). Run the command with the server
  stopped when using embedded Qdrant, which allows one process at a time.

## Configuration

Settings are read from the environment, or from `.env.local` in the project root. The ones you are
likely to change (all of them are in [.env.example](.env.example) and `api/app/config.py`):

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | | Embeddings. Required to upload or ask |
| `GROQ_API_KEY` | | Chat model. Required to ask |
| `READ_PICTURES` | `true` | Read pages with drawings and photos with a vision model at upload |
| `VISION_MODEL` | `gemini-3.1-flash-lite` | The first picture reader. Same Gemini key |
| `GROQ_VISION_MODEL` | `qwen/qwen3.8-27b` | Second picture reader, used with `GROQ_API_KEY`. Empty switches it off |
| `GROQ_VISION_RPM` | `2` | Picture pages started per minute on Groq. `0` turns pacing off |
| `OPENROUTER_VISION_MODEL` | `nvidia/nemotron-3.5-super-vl:free` | Third picture reader, used with `OPENROUTER_API_KEY`. Empty switches it off |
| `VISION_RPM` | `12` | Picture pages started per minute (the free limit is 15). `0` turns pacing off |
| `VISION_MAX_PAGES` | `120` | Picture pages read per document; the rest are reported as unread |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Backup chat model on the Gemini key, tried when Groq fails or is rate-limited. A thinking model such as `gemini-3.5-flash` can run out of tokens thinking and return no answer |
| `OPENROUTER_API_KEY` | | Optional third chat provider and picture reader. Its free models need "free model training" allowed in your OpenRouter privacy settings, so passages and page images sent to it may be used for training |
| `AUTH_EMAIL`, `AUTH_PASSWORD` | | Set both to require a login. Leave blank for none |
| `QDRANT_URL`, `QDRANT_API_KEY` | | Use a Qdrant server. Blank stores vectors in `data/qdrant` |
| `DOC_TTL_MINUTES` | `0` | `0` keeps documents until deleted; a number expires them after that long |
| `MAX_UPLOAD_MB`, `MAX_PAGES`, `MAX_DOCS_PER_WORKSPACE` | `100`, `400`, `30` | Upload limits |
| `EMBED_DAILY_TOKEN_CAP` | `2000000` | Uploads pause for the day once this many embedding tokens are used |

## Deploy to a server

1. Get the project onto the server. Either clone it there (`git clone <repository url> doclens`),
   or copy it from your computer, which leaves out secrets, `data/` and build folders:

   ```bash
   rsync -av --exclude-from=.dockerignore ./ user@server:doclens/
   ```

2. On the server, in `doclens/`, create `.env.local` with your keys, and set `AUTH_EMAIL` and
   `AUTH_PASSWORD`. Without them anyone who can reach the server can read your documents and spend
   your quotas. Put a value that contains `$` in single quotes, or Compose drops part of it.

Then pick one of the two. Both need Docker Compose 2.24 or newer (use `docker-compose` if that is
what the server has).

### With a domain name and HTTPS, behind nginx

The site and the API share one address, and the two containers accept connections from the server
itself only.

1. Put this in `.env` next to `docker-compose.yml`. Keep the file: without it Compose falls back to
   ports 3000 and 8000 and builds a `localhost` address into the web app.

   ```bash
   BIND_IP=127.0.0.1
   PUBLIC_API_URL=/api
   FORWARDED_ALLOW_IPS=*
   ```

   If 8000 or 3000 is taken on the server, add `API_PORT` and `WEB_PORT`.
2. Start it: `docker compose up -d --build`.
3. Install [deploy/nginx.conf](deploy/nginx.conf) as described at its top.
4. Point the domain at the server, then add HTTPS: `sudo certbot --nginx -d your.domain`.

### By IP address, on a home network or VPN

Start it with the address you will type in the browser, then open that address on port 3000. Ports
3000 and 8000 must be reachable.

```bash
PUBLIC_HOST=192.168.1.50 docker compose up -d --build
```

`PUBLIC_HOST` is built into the web app and is the only origin the API accepts, so use the same
address in the browser, and rebuild if it changes. This is plain HTTP: do not expose it to the
internet.

To update either setup, run `git pull` (or copy again) and `docker compose up -d --build`. To stop:
`docker compose down`.

## Tests

```bash
./verify.sh
```

Runs lint, type checks, the API tests, the web unit tests and the end-to-end tests. None of them
need API keys: they use a fake embedder, an in-memory Qdrant and a fake server. The end-to-end tests
use the Chrome installed on your machine.

## Limits and privacy

- Scanned pages (images without text) are skipped: there is no OCR.
- Pages with drawings, diagrams or photos are read by a vision model at upload, and what it saw is
  indexed as text. Such an answer is tagged "from a picture" and has no highlight, and the model can
  misread a drawing, so open the cited page. Turn it off with `READ_PICTURES=false`. Documents
  uploaded before this existed need uploading again. See the note below.

> **Note: how pictures are read.** Each page that holds a picture is rendered to an image and sent
> to a vision model. If the first model cannot read it (quota spent, outage, rejected request), the
> next one is asked, so a free quota running out does not leave the rest of a document unread. A
> model that keeps refusing for its limits is skipped for 10 minutes. A backup runs only if its key
> is set.
>
> | Order | Model | Free limit | Who gets the page image |
> |---|---|---|---|
> | 1 | Gemini `gemini-3.1-flash-lite` | 15 requests a minute, plus a daily limit | Google |
> | 2 | Groq `qwen/qwen3.8-27b` | 8,000 tokens a minute and 200,000 a day: about 2 pages a minute, 50 to 70 a day | Groq |
> | 3 | OpenRouter `nvidia/nemotron-3.5-super-vl:free` | about 50 requests a day without bought credits | OpenRouter and NVIDIA |
>
> With Gemini alone, 100 picture pages add about 8 minutes to indexing. Free tiers may use what you
> send to train or improve models (Gemini's does, and the OpenRouter free model requires it), so for
> private documents use paid keys or turn picture reading off. Limits were checked in December 2026.

- A quote check proves the quote exists, not that it answers the question. Tables lose their columns
  in text, so DocLens shows the model whole pages and follows quoted "see ..." pointers, but you
  should still open the cited page.
- Groq's free tier allows 8,000 tokens a minute for the default model. A question that hits the
  limit is answered by the Gemini backup straight away, so its text goes to Google as well; on a
  free Gemini key Google may use it to improve its products (see `.env.example`).
- **Large PDFs index slowly on Gemini's free tier.** It rate-limits (HTTP 429) after about 100
  passages a minute; DocLens waits as long as Google asks and carries on, and the progress bar keeps
  moving. In testing a 160-page document took about 3 minutes. A daily limit applies as well: see
  your limits at <https://aistudio.google.com/rate-limit>. A key with billing enabled is much faster.
- On Gemini's free tier Google may use submitted content to improve its products. For documents
  that must stay private, use a key with billing enabled.
- The optional login is meant for a personal or demo deployment: an email and password set in the
  environment. The cookie is marked `Secure` over HTTPS. Treat it as a lock on a private demo,
  not as a user system.
- More in [ARCHITECTURE.md](ARCHITECTURE.md#known-limits).

## License

[MIT](LICENSE)

## Project layout

| Folder | Contents |
|---|---|
| `api/` | FastAPI backend, its tests and scripts ([api/README.md](api/README.md)) |
| `web/` | Next.js app and its tests ([web/README.md](web/README.md)) |
| `eval/` | Evaluation questions for the sample manual |
| `deploy/` | nginx site for a server with a domain name |
| `docs/` | The demo GIF and the two videos used by this README |
