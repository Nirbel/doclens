# Limits and privacy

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
- More in [ARCHITECTURE.md](../ARCHITECTURE.md#known-limits).

## Guests

With `GUEST_MODE=true` anyone can ask about the example manual, and only that. A guest cannot
upload, delete, open your documents or saved chats, or run the evaluation: every route that is not
on the short list in `api/app/auth.py` answers 403.

- A guest's questions go to the same providers as yours and use your quota, up to
  `GUEST_DAILY_TOTAL` a day. A question that fails still counts.
- A guest can get the model to write unrelated text next to a real quote: the check covers the
  quote, not the wording of the claim.
- The count per address is kept in memory, so a restart resets it. The daily total is saved.
- Guest chats are not stored on the server.
