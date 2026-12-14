# DocLens API

Python 3.12 and FastAPI, written without LangChain or LlamaIndex so every layer can be read.
The big picture is in [../ARCHITECTURE.md](../ARCHITECTURE.md).

## Reading order

Read the modules in the order a question travels through them.

| # | Module | Role |
|---|---|---|
| 1 | `app/main.py` | App wiring, startup, `/health` |
| 2 | `app/routes.py` | Every HTTP route, workspace check, throttling, server-sent events |
| 3 | `app/services.py` | Builds the parts; the ingest job and the expiry sweep |
| 4 | `app/config.py` | Every setting, read once |
| 5 | `app/text.py` | One normalize and tokenizer shared by chunking, sparse search and quote checks |
| 6 | `app/ingest.py` | PDF to pages to passages (offsets index pdfium's page text) |
| 7 | `app/isolated.py` | Run pdfium work in a child process with a timeout |
| 8 | `app/embed.py` | Gemini embedding client, plus a deterministic fake for tests |
| 9 | `app/sparse.py` | Text to a sparse vector (crc32 ids, saturating term frequency) |
| 10 | `app/vectordb.py` | The only module that talks to Qdrant |
| 11 | `app/retrieve.py` | Hybrid search and the abstain gate |
| 12 | `app/vision.py` | Finds picture pages, renders them, has a vision model describe them |
| 13 | `app/llm.py` | Chat providers (Groq, Gemini, OpenRouter) with failover |
| 14 | `app/answer.py` | Prompt, whole-page context, section lookup, claims, retry, abstain, events |
| 15 | `app/verify.py` | A quote must appear in the passage it cites |
| 16 | `app/locate.py` | Quote to rectangles on the page (not on rotated pages) |
| 17 | `app/limits.py` | Daily token budget, rate limiter, replay cache |
| 18 | `app/evaluate.py` | Run eval cases (JSON in, JSON out), used by the CLI and the API |
| 19 | `app/tracing.py` | Span interface and the privacy rule (no exporter wired up yet) |
| 20 | `app/docs.py` | Documents on disk, one folder each |
| 21 | `app/auth.py` | Optional login: signed `httpOnly` session cookie, rate-limited attempts |
| 22 | `app/chats.py` | Chat history, one JSON file per chat in `data/chats` |

## Routes

| Route | Does |
|---|---|
| `GET /health` | What is configured (names only, never values) |
| `POST /documents`, `GET /documents`, `DELETE /documents/{id}` | Upload, list, delete |
| `GET /documents/{id}/events` | Indexing progress (server-sent events) |
| `GET /documents/{id}/file` | The PDF, with range support |
| `POST /chat` | Ask a question; streams `stage`, `retrieval`, `claim`, then `done` or `abstain` |
| `GET /highlight` | Rectangles for a quote on a page |
| `GET /similar` | Passages similar to a given passage |
| `GET /chats`, `GET/PUT/DELETE /chats/{id}` | Saved chat history |
| `POST /eval/run` | Run a cases file (streams progress, ends with the report) |
| `POST /auth/login`, `POST /auth/guest`, `POST /auth/logout`, `GET /auth/me` | Session cookie |

## Login

Set `AUTH_EMAIL` and `AUTH_PASSWORD` and every route except `/health` and `/auth/*` answers 401
without the session cookie. Leave either blank and the API is open, which is what development and
the tests use. The password is compared as plain text from the environment (marked `shortcut:` in
`app/auth.py`), and the cookie is `Secure` when the visitor came over HTTPS.

With `GUEST_MODE=true`, `POST /auth/guest` gives a guest session. It opens only the routes in
`GUEST_ROUTES` (403 elsewhere), always on the guest library, with a daily cap on `POST /chat`.

## Commands

```bash
uv sync                                    # install
uv run python -m scripts.smoke_services    # do Gemini, Groq and Qdrant answer?
uv run python -m scripts.run_eval ../eval/cases.example.json --out ../eval/report.json
uv run pytest                              # tests (no API keys needed)
uv run ruff check . && uv run mypy app scripts
```

From the project root, `./run.sh` starts the API and the web app, and `./verify.sh` runs every check.
