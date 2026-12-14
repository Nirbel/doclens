"""PDF to pages to chunks.

Text comes from pdfium. Its text-page index space is also what `locate.py` uses to find
characters on the page, so chunk offsets are positions in the raw page text and are never
adjusted. pdfium also reorders right-to-left text into logical order, so Hebrew arrives
readable.

Scanned pages have no text layer and are reported, not guessed at: there is no OCR in v1.
"""

import re
import uuid

import pypdfium2 as pdfium

from app.models import Chunk, DocMeta, PageText
from app.text import hebrew_order_suspect, normalize, script_of

NAMESPACE = uuid.UUID("5c8f5a6e-0d1b-4c7e-9a52-3f1d9e2b7a10")
MIN_CHUNK_CHARS = 30
MIN_PAGE_CHARS = 20
SENTENCE_END = re.compile(r"[.!?…؟]\s|\n\n")


class IngestError(Exception):
    """A document cannot be indexed. `message` is safe to show to the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message


def validate_pdf_header(head: bytes) -> None:
    if b"%PDF-" not in head[:1024]:
        raise IngestError("not_pdf", "This file is not a PDF.")


def extract_document(pdf_path: str, max_pages: int) -> list[PageText]:
    """Raw text of every page. Runs in a child process (see isolated.py)."""
    try:
        document = pdfium.PdfDocument(pdf_path)
    except pdfium.PdfiumError as error:
        if "password" in str(error).lower():
            raise IngestError("encrypted", "This PDF is password protected.") from error
        raise IngestError("unreadable", "This PDF could not be read.") from error
    try:
        if len(document) > max_pages:
            raise IngestError(
                "too_many_pages", f"This PDF has {len(document)} pages; the limit is {max_pages}."
            )
        pages = []
        for index in range(len(document)):
            text_page = document[index].get_textpage()
            pages.append(PageText(page=index + 1, text=text_page.get_text_range()))
        return pages
    finally:
        document.close()


def chunk_spans(raw: str, size: int, overlap: int) -> list[tuple[int, int]]:
    """Cut raw text into overlapping windows that end at sentence or word boundaries.

    Returns (start, end) offsets into `raw` with surrounding whitespace trimmed.
    """
    spans: list[tuple[int, int]] = []
    start = 0
    while start < len(raw):
        end = min(start + size, len(raw))
        if end < len(raw):
            end = _snap_end(raw, start, end)
        trimmed_start, trimmed_end = _trim(raw, start, end)
        if trimmed_end - trimmed_start >= MIN_CHUNK_CHARS:
            spans.append((trimmed_start, trimmed_end))
        if end >= len(raw):
            break
        start = _snap_start(raw, max(end - overlap, start + 1), end)
    return spans


def _snap_end(raw: str, start: int, end: int) -> int:
    """Prefer ending after a sentence in the last 30% of the window, else at whitespace."""
    window_floor = start + int((end - start) * 0.7)
    last_sentence = None
    for match in SENTENCE_END.finditer(raw, window_floor, end):
        last_sentence = match.end()
    if last_sentence is not None:
        return last_sentence
    cut = max(raw.rfind(" ", window_floor, end), raw.rfind("\n", window_floor, end))
    return cut + 1 if cut != -1 else end


def _snap_start(raw: str, start: int, limit: int) -> int:
    """Move forward to the start of the next word so a chunk never begins mid-word."""
    for index in range(start, limit):
        if raw[index].isspace():
            return index + 1
    return start


def _trim(raw: str, start: int, end: int) -> tuple[int, int]:
    while start < end and raw[start].isspace():
        start += 1
    while end > start and raw[end - 1].isspace():
        end -= 1
    return start, end


def build_chunks(
    meta: DocMeta, pages: list[PageText], size: int, overlap: int
) -> tuple[list[Chunk], DocMeta]:
    """Chunks for every page with text, plus the metadata learned on the way."""
    chunks: list[Chunk] = []
    empty_pages: list[int] = []
    for page in pages:
        if len(page.text.strip()) < MIN_PAGE_CHARS:
            empty_pages.append(page.page)
            continue
        for index, (start, end) in enumerate(chunk_spans(page.text, size, overlap)):
            chunk_id = str(uuid.uuid5(NAMESPACE, f"{meta.doc_id}:{page.page}:{index}"))
            chunks.append(
                Chunk(
                    id=chunk_id,
                    doc_id=meta.doc_id,
                    workspace_id=meta.workspace_id,
                    doc_name=meta.name,
                    page=page.page,
                    char_start=start,
                    char_end=end,
                    text=page.text[start:end],
                    expires_at=meta.expires_at,
                )
            )
    if not chunks:
        raise IngestError(
            "no_text",
            "This PDF has no text layer (it may be a scan). Scanned PDFs are not supported yet.",
        )
    return chunks, _with_findings(meta, pages, chunks, empty_pages)


def build_picture_chunks(
    meta: DocMeta, page: int, page_chars: int, description: str, size: int, overlap: int
) -> list[Chunk]:
    """Passages of what a vision model saw on `page`.

    Offsets continue after the page text (`page_chars` long), so these passages sort after it
    and never overlap it. They index the description, not the page: nothing can be highlighted.
    """
    return [
        Chunk(
            id=str(uuid.uuid5(NAMESPACE, f"{meta.doc_id}:{page}:picture:{index}")),
            doc_id=meta.doc_id,
            workspace_id=meta.workspace_id,
            doc_name=meta.name,
            page=page,
            char_start=page_chars + start,
            char_end=page_chars + end,
            text=description[start:end],
            expires_at=meta.expires_at,
            kind="picture",
        )
        for index, (start, end) in enumerate(chunk_spans(description, size, overlap))
    ]


def _with_findings(
    meta: DocMeta, pages: list[PageText], chunks: list[Chunk], empty_pages: list[int]
) -> DocMeta:
    sample = " ".join(page.text for page in pages[:8])
    warnings = list(meta.warnings)
    if empty_pages:
        warnings.append(f"{len(empty_pages)} page(s) have no text and were skipped.")
    if hebrew_order_suspect(normalize(sample)):
        warnings.append("The Hebrew text looks reversed; answers about it may be unreliable.")
    return meta.model_copy(
        update={
            "pages": len(pages),
            "chunks": len(chunks),
            "empty_pages": empty_pages,
            "language": script_of(sample, min_letters=20),
            "warnings": warnings,
        }
    )
