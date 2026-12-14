# Configuration

Settings are read from the environment, or from `.env.local` in the project root. The ones you are
likely to change (all of them are in [.env.example](../.env.example) and `api/app/config.py`):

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
| `AUTH_EMAIL`, `AUTH_PASSWORD` | | Set both to require a login. Leave blank for none. With a login, the API reference at `/docs` is not served |
| `GUEST_MODE` | `false` | Lets visitors ask about the example manual without the login. Needs a login to be set |
| `GUEST_DAILY_PER_VISITOR`, `GUEST_DAILY_TOTAL` | `10`, `100` | Guest questions a day (UTC): for one address, and for all guests together |
| `QDRANT_URL`, `QDRANT_API_KEY` | | Use a Qdrant server. Blank stores vectors in `data/qdrant` |
| `DOC_TTL_MINUTES` | `0` | `0` keeps documents until deleted; a number expires them after that long |
| `MAX_UPLOAD_MB`, `MAX_PAGES`, `MAX_DOCS_PER_WORKSPACE` | `100`, `400`, `30` | Upload limits |
| `EMBED_DAILY_TOKEN_CAP` | `2000000` | Uploads pause for the day once this many embedding tokens are used |
