<p align="center"><img src="docs/media/logo.png" alt="DocLens logo" width="96"></p>

# DocLens - Question Answering over PDFs with Hybrid Search and Quote Checking

## Overview

This project answers questions about PDF documents, in English or Hebrew. You upload a PDF, such as
a manual, ask a question, and get an answer made of claims, each with a quote from the document and
the page it is on. The goal is an answer you can check: a quote that cannot be found in the document
is dropped, and when nothing is left DocLens says it did not find the answer. The passages and their
vectors are stored in a Qdrant database, and your files and chats stay in a local folder.

- Click a quote to see it highlighted on the PDF page.
- Ask in Hebrew about an English document.
- Choose which documents a question searches, and come back to old chats.
- See the steps behind each answer, and test it on your own questions.

![DocLens answering questions about the sample manual: a cited answer, the quote highlighted on the page, an answer read from a drawing, the search Inspector, a question it declines, and the Hebrew interface](docs/media/demo.gif)

A real run on the sample manual, with indexing shown at 6x speed. A 40-second tour with narration:

https://github.com/user-attachments/assets/596a4507-1e74-4716-99c8-6251198e36b3

Try it at <https://doclens.duckdns.org>: press **Try it as a guest** to ask about the example manual,
a few questions a day. For your own PDFs, run it yourself with the
[setup instructions](#setup-instructions).

## Project Stages

```mermaid
graph TD
    A[Read the PDF: page text, and a description of each drawing] --> B[Split into short passages, each inside one page]
    B --> C[Index each passage in Qdrant: a vector and keyword weights]
    C --> D[Search both ways and merge the results]
    D --> E[The model reads whole pages and writes claims with quotes]
    E --> F[Check every quote and highlight it on the page]
```

## How It Works

A question can match a passage in two ways. The passage can mean the same thing in other words, or
it can use the same words. A vector search finds the first kind, and it also works between Hebrew
and English. A keyword search (BM25) finds the second: names, part numbers, exact terms. DocLens
runs both and merges the two by rank, because their scores are on different scales. This is called
hybrid search.

1. **Reading the PDF**
   - pdfium extracts the text page by page.
   - A vision model describes the drawings, so they can be searched like any other text.
2. **Splitting into passages**
   - Passages are short, overlap a little, and never cross a page.
   - Small passages make the search precise, and every quote belongs to one page.
3. **Indexing**
   - Each passage gets a Gemini embedding and BM25 weights, on words and on letter trigrams.
   - Both are stored in Qdrant, which runs inside the API by default, so there is no extra server.
4. **Searching**
   - A question runs both searches, and the results are merged by rank.
5. **Answering**
   - The model reads the whole pages of the best matches and returns claims with quotes.
   - If one provider is busy, the next one answers: Groq, then Gemini, then OpenRouter.
6. **Checking the quotes**
   - Plain code looks for every quote in the document. Numbers and negations must match exactly.
   - The quote is highlighted on the PDF page.

The same steps as a 75-second narrated walk-through:

https://github.com/user-attachments/assets/f1168ee7-b1ab-4164-865b-ea72fde384b9

Why each part is built this way: [ARCHITECTURE.md](ARCHITECTURE.md).

## Project Structure

```bash
.
├── api/                     # FastAPI backend (Python)
│   ├── app/
│   │   ├── main.py          # builds the services and mounts the routes
│   │   ├── routes.py        # HTTP routes
│   │   ├── auth.py          # optional sign-in from the settings
│   │   ├── ingest.py        # PDF to pages to passages
│   │   ├── vision.py        # describes drawings and photos with a vision model
│   │   ├── embed.py         # Gemini embeddings
│   │   ├── sparse.py        # word and letter-trigram vectors
│   │   ├── vectordb.py      # everything that talks to Qdrant
│   │   ├── retrieve.py      # finds the passages for a question
│   │   ├── llm.py           # chat models, tried in order
│   │   ├── answer.py        # retrieve, draft, verify, locate
│   │   ├── verify.py        # checks that a quote is in the document
│   │   ├── locate.py        # turns a quote into rectangles on the page
│   │   └── evaluate.py      # measures retrieval and answers
│   ├── scripts/             # service check, evaluation runner, sample maker
│   └── tests/               # pytest, no API keys needed
├── web/                     # Next.js app
│   ├── src/                 # pages, components and client logic
│   └── e2e/                 # Playwright tests against a fake server
├── eval/                    # questions for the sample manual
├── deploy/                  # nginx site for a server with a domain
├── docs/                    # configuration, deployment, limits and demo media
├── docker-compose.yml       # API and web containers
├── run.sh                   # starts both locally
└── verify.sh                # runs every check
```

## Prerequisites

- Python 3.12+ with [uv](https://docs.astral.sh/uv/)
- Node 22+ with [pnpm](https://pnpm.io/)
- A free [Gemini API key](https://aistudio.google.com/apikey), for embeddings
- A free [Groq API key](https://console.groq.com/keys), for the chat model

## Setup Instructions

1. Clone the repository

   ```bash
   git clone https://github.com/Nirbel/doclens.git
   cd doclens
   ```

2. Add your keys. Create `.env.local` from the example, then fill in `GEMINI_API_KEY` and
   `GROQ_API_KEY`

   ```bash
   cp .env.example .env.local
   ```

3. Install the dependencies

   ```bash
   (cd api && uv sync)
   (cd web && pnpm install)
   ```

4. Start the API and the web app

   ```bash
   ./run.sh
   ```

5. Open <http://localhost:3000> and press **Try the example manual**, or upload your own PDF

The example is a 10-page manual for a compressor that does not exist. Some questions to try:

- *How often should the intake filter element be replaced?*
- *Which letter marks the intake filter in the air circuit drawing?* The answer is only in the drawing.
- *How loud is the compressor?* The manual does not say, so DocLens should decline.

With Docker instead: put the keys in `.env.local` and run `docker compose up -d --build`.

## Notes

- If port 8000 or 3000 is taken: `API_PORT=8010 WEB_PORT=3001 ./run.sh`.
- Free tiers may use what you send, including page images, to train or improve models (Gemini's
  does, and the free OpenRouter models require it). Use paid keys for private documents.
- Scanned pages without text are skipped: there is no OCR.
- A quote check shows that the quote exists, not that it answers the question. Open the cited page.
- All settings are in [docs/CONFIGURATION.md](docs/CONFIGURATION.md), server setup in
  [docs/DEPLOY.md](docs/DEPLOY.md), and the longer list of limits in [docs/LIMITS.md](docs/LIMITS.md).

## Results

Measured in December 2026 on [20 questions](eval/cases.example.json) about the sample manual, 6 of
them unanswerable and 5 in Hebrew:

| Measure | Result |
|---|---|
| Right page among the top 8 passages | 14 of 14 |
| Right page ranked first | 13 of 14 |
| Answers citing the right page | 14 of 14 |
| Unanswerable questions declined | 6 of 6 |

The sample is only 12 passages, so this shows that the system works, not how good it is on large
documents. To run it, load the example manual first, then use the `/eval` page, or stop the server
and run:

```bash
cd api && uv run python -m scripts.run_eval ../eval/cases.example.json --out ../eval/report.json
```

`./verify.sh` runs the lint, type checks and tests.

## Future Work

- OCR for scanned pages.
- Measure on larger documents.
- Highlights on rotated pages.
- Connect Langfuse tracing.

## Credits

- [Qdrant](https://qdrant.tech/), [FastAPI](https://fastapi.tiangolo.com/),
  [PDFium](https://github.com/pypdfium2-team/pypdfium2) and [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz)
- [Next.js](https://nextjs.org/), [react-pdf](https://github.com/wojtekmaj/react-pdf),
  [Tailwind CSS](https://tailwindcss.com/), [shadcn/ui](https://ui.shadcn.com/) and [Lucide](https://lucide.dev/)
- Models from [Google](https://ai.google.dev/), [Groq](https://groq.com/) and [OpenRouter](https://openrouter.ai/)
- Video narration voice: [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M)

## License

[MIT](LICENSE)
