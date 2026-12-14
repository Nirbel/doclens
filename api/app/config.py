"""Settings for the API, read from the environment and from `.env.local` in development.

Everything configurable lives here so the other modules never touch `os.environ`.
Secrets are only ever read on the server; `/health` reports whether they are set,
never their values.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# api/app/config.py -> project root is two levels above this package.
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env.local", extra="ignore")

    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    # Empty QDRANT_URL means embedded mode: the same Qdrant client API, stored in data/qdrant.
    # A URL means a Qdrant server (Cloud with a key, or a local Docker container without one).
    qdrant_url: str = ""
    qdrant_api_key: str = ""

    # Login: an email and a password from the environment. Leave either one blank to run
    # without a login (development and tests).
    auth_email: str = ""
    auth_password: str = ""
    session_days: int = 7

    # Guest mode: visitors may ask about the example manual without signing in, a few questions a
    # day. It needs a login to be set; without one everyone is the owner anyway.
    guest_mode: bool = False
    guest_daily_per_visitor: int = 10
    guest_daily_total: int = 100  # all visitors together, so a day's cost has a ceiling

    collection_prefix: str = "dev_"
    uploads: Literal["public", "off"] = "public"

    # Embedding tokens that uploads may spend per day (about ten 100-page documents). A guard
    # against burning a free quota, provisional until real usage is measured.
    embed_daily_token_cap: int = 2_000_000

    max_docs_per_workspace: int = 30
    max_upload_mb: int = 100
    max_pages: int = 400
    # 0 keeps a document (its file and its vectors) until its owner deletes it. A public demo
    # that should not hold strangers' files sets a number of minutes instead.
    doc_ttl_minutes: int = 0

    # Chunking, in characters of raw page text (about 250 tokens).
    chunk_chars: int = 900
    chunk_overlap_chars: int = 130

    # Retrieval. The legs are the ranked lists Qdrant fuses; the ablation in /eval varies them.
    # dense counts double until the ablation says otherwise: two lexical legs would otherwise
    # outvote the only leg that works across languages.
    hybrid_legs: tuple[str, ...] = ("dense", "words", "grams")
    rrf_weights: dict[str, float] = {"dense": 2.0, "words": 1.0, "grams": 1.0}
    top_k: int = 8
    prefetch_limit: int = 24

    # Cosine floor on the best dense hit. None means "not calibrated yet": the gate is off and
    # /health says so. A number only belongs here after measuring it on real documents.
    dense_gate_floor: float | None = None

    # A quote that is not a verbatim substring still passes if it is this similar (0-100).
    verify_fuzzy_threshold: float = 90.0
    verify_min_quote_chars: int = 12

    groq_model: str = (
        "openai/gpt-oss-120b"  # llama-3.3-70b-versatile is gone; smoke_services checks
    )
    # The chat backup, tried when Groq is rate-limited. It reuses GEMINI_API_KEY.
    gemini_model: str = "gemini-3.1-flash-lite"
    openrouter_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"  # llama-3.3 free is gone

    # Pictures. Pages that hold a drawing, photo or diagram are read by a vision model at upload
    # and indexed as text. The page image goes to Google with the Gemini key. A page Gemini cannot
    # read goes to the backups below, in this order, each with its own key from above; an empty
    # model name switches a backup off.
    read_pictures: bool = True
    vision_model: str = "gemini-3.1-flash-lite"
    vision_max_pages: int = 120  # per document; the rest are left unread and reported
    vision_concurrency: int = 2
    vision_rpm: int = 12  # the free limit is 15 and the chat backup shares it; 0 is no pacing
    groq_vision_model: str = "qwen/qwen3.8-27b"
    groq_vision_rpm: int = 2  # a page costs about 4,000 of Groq's 8,000 tokens a minute
    openrouter_vision_model: str = "nvidia/nemotron-3.5-super-vl:free"
    llm_concurrency: int = 4
    ingest_concurrency: int = 1
    extract_timeout_seconds: float = 60.0

    # Requests per minute and burst size for each client (by IP and by workspace).
    rate_per_minute: float = 30.0
    rate_burst: int = 10
    sweep_interval_seconds: float = 60.0
    web_origin: str = "http://localhost:3000"  # the only origin allowed by CORS

    data_dir: Path = PROJECT_ROOT / "data"

    def missing_for_embeddings(self) -> tuple[str, ...]:
        return _missing(GEMINI_API_KEY=self.gemini_api_key)

    def missing_for_chat(self) -> tuple[str, ...]:
        """Chat needs one provider with a key. GROQ_API_KEY is named because it is the first."""
        keys = (self.groq_api_key, self.gemini_api_key, self.openrouter_api_key)
        return () if any(key.strip() for key in keys) else ("GROQ_API_KEY",)

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_email.strip() and self.auth_password)

    @property
    def guest_enabled(self) -> bool:
        return self.guest_mode and self.auth_enabled

    @property
    def vectordb_mode(self) -> Literal["server", "embedded"]:
        return "server" if self.qdrant_url.strip() else "embedded"


def _missing(**values: str) -> tuple[str, ...]:
    """Names of the variables whose value is blank, so callers can report them all at once."""
    return tuple(name for name, value in values.items() if not value.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
