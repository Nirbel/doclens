"""Data shapes shared across the API. Plain pydantic models, no behaviour."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

DocStatus = Literal["queued", "extracting", "embedding", "ready", "failed"]
PUBLIC_WORKSPACE = "public"
OWNER_WORKSPACE = "00000000-0000-0000-0000-000000000001"  # the web app's library
# Holds the example manual for visitors. Not "public", which every search includes.
GUEST_WORKSPACE = "guest"


class PageText(BaseModel):
    """Raw text of one PDF page, exactly as pdfium returned it. Page numbers start at 1."""

    page: int
    text: str


class Chunk(BaseModel):
    """A passage of one page. `char_start/char_end` index the raw page text."""

    id: str
    doc_id: str
    workspace_id: str
    doc_name: str
    page: int
    char_start: int
    char_end: int
    text: str
    expires_at: float | None = None
    # "picture" is what a vision model saw on the page, written as text. Its offsets continue
    # after the page text and point into that description, not into the page.
    kind: Literal["text", "picture"] = "text"


class DocMeta(BaseModel):
    doc_id: str
    workspace_id: str
    name: str
    status: DocStatus = "queued"
    progress: float = 0.0
    pages: int = 0
    chunks: int = 0
    language: Literal["he", "en", "unknown"] = "unknown"
    empty_pages: list[int] = Field(default_factory=list)
    picture_pages: list[int] = Field(default_factory=list)  # pages whose pictures were read
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    created_at: float
    expires_at: float | None = None


class Scope(BaseModel):
    """Which passages a question may see: the caller's workspace plus the public samples."""

    workspace_id: str
    doc_ids: list[str] | None = None
    page_min: int | None = None
    page_max: int | None = None


class LegScore(BaseModel):
    rank: int
    score: float


class Hit(BaseModel):
    chunk: Chunk
    score: float  # Qdrant's fused (RRF) score, a rank-based number and not a similarity
    legs: dict[str, LegScore] = Field(default_factory=dict)


class SearchResult(BaseModel):
    hits: list[Hit]
    dense_top: float | None  # best cosine similarity, the number the abstain gate looks at
    trace: dict[str, object]  # filter and per-leg details, shown in the Inspector


class Rect(BaseModel):
    """A rectangle on a page, as fractions (0..1) of its width and height from the top left."""

    x: float
    y: float
    w: float
    h: float


class Claim(BaseModel):
    text: str
    source: int  # 1-based number of the source passage the model cited
    quote: str


class Draft(BaseModel):
    answerable: bool
    claims: list[Claim] = Field(default_factory=list)
    # Titles of sections the sources point to ("see ...") that the model needs but was not given.
    lookup: list[str] = Field(default_factory=list)

    @field_validator("lookup", mode="before")
    @classmethod
    def _clean_lookup(cls, value: object) -> list[str]:
        # A model may send null or a stray number; a bad bonus field must not sink the answer.
        items = value if isinstance(value, list) else []
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]


class VerifiedClaim(BaseModel):
    text: str
    chunk_id: str  # the passage the quote was found in, for "similar passages"
    doc_id: str
    doc_name: str
    page: int
    char_start: int
    char_end: int
    quote: str  # the passage as it appears in the document, not as the model wrote it
    method: Literal["exact", "fuzzy"]
    score: float
    rects: list[Rect] = Field(default_factory=list)
    kind: Literal["text", "picture"] = "text"  # a picture claim has no highlight on the page


class Gate(BaseModel):
    """Whether the best passage is similar enough to try answering at all."""

    status: Literal["off", "pass", "below_floor", "no_results"]
    score: float | None
    floor: float | None  # None means the floor has not been calibrated yet


class Retrieval(BaseModel):
    result: SearchResult
    gate: Gate


class Turn(BaseModel):
    question: str = Field(max_length=2000)
    answer: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    """History travels with the request, so the server keeps no conversation state."""

    message_id: str = Field(min_length=8, max_length=64)
    question: str = Field(min_length=1, max_length=1000)
    history: list[Turn] = Field(default_factory=list, max_length=6)
    doc_ids: list[str] | None = None
    page_min: int | None = Field(default=None, ge=1)
    page_max: int | None = Field(default=None, ge=1)
