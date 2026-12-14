"""PDF extraction, chunk offsets and the failure modes of arbitrary uploaded files."""

from pathlib import Path

import pypdfium2 as pdfium
import pytest

from app.ingest import (
    IngestError,
    build_chunks,
    chunk_spans,
    extract_document,
    validate_pdf_header,
)
from app.isolated import IsolatedTimeout, run_isolated
from app.models import DocMeta, PageText
from tests.pdfs import ENGLISH_PAGE, HEBREW_PAGE, NEEDS_HEBREW_FONT, make_pdf

needs_hebrew = pytest.mark.skipif(not NEEDS_HEBREW_FONT, reason="needs macOS Arial for Hebrew")


def _meta() -> DocMeta:
    return DocMeta(doc_id="d1", workspace_id="w1", name="doc.pdf", created_at=0.0)


def test_pdfium_text_range_matches_count_chars(tmp_path: Path) -> None:
    """Chunk offsets index pdfium's text page, so its length must equal count_chars()."""
    pdf = make_pdf(tmp_path / "a.pdf", [ENGLISH_PAGE])
    document = pdfium.PdfDocument(str(pdf))
    text_page = document[0].get_textpage()
    assert len(text_page.get_text_range()) == text_page.count_chars()


def test_extract_returns_one_entry_per_page(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [ENGLISH_PAGE, ENGLISH_PAGE])
    pages = extract_document(str(pdf), max_pages=10)
    assert [p.page for p in pages] == [1, 2]
    assert "500 operating hours" in pages[0].text


@needs_hebrew
def test_hebrew_extracts_in_logical_order_including_a_mixed_line(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "he.pdf", [HEBREW_PAGE])
    text = extract_document(str(pdf), max_pages=10)[0].text
    assert "המסנן מוחלף כל חמש מאות שעות עבודה." in text
    # digits and a Latin word inside a right-to-left line must keep their order and neighbours
    assert "גבוה מ 0.5 בר ולבדוק Filter שנתי" in text


def test_too_many_pages_is_refused(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [ENGLISH_PAGE] * 3)
    with pytest.raises(IngestError) as error:
        extract_document(str(pdf), max_pages=2)
    assert error.value.code == "too_many_pages"


def test_garbage_file_is_unreadable_not_a_crash(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7\nthis is not really a pdf")
    with pytest.raises(IngestError) as error:
        extract_document(str(bad), max_pages=10)
    assert error.value.code == "unreadable"


def test_header_check_rejects_other_file_types() -> None:
    validate_pdf_header(b"%PDF-1.4 ...")
    with pytest.raises(IngestError):
        validate_pdf_header(b"PK\x03\x04 zip file")


def test_chunks_cover_the_text_and_offsets_point_at_the_raw_text() -> None:
    raw = " ".join(f"Sentence number {i} says something useful about filters." for i in range(40))
    spans = chunk_spans(raw, size=300, overlap=60)
    assert len(spans) > 3
    assert spans[0][0] == 0 and spans[-1][1] == len(raw)
    for start, end in spans:
        assert raw[start:end].strip() == raw[start:end]  # trimmed
        assert end - start <= 300
        assert raw[start] != " "
    for (_, previous_end), (next_start, _) in zip(spans, spans[1:], strict=False):
        assert next_start < previous_end  # overlap, so no sentence is cut off from its context


def test_chunk_starts_on_a_word_boundary() -> None:
    raw = "alpha beta gamma delta epsilon " * 30
    for start, _ in chunk_spans(raw, size=200, overlap=40)[1:]:
        assert raw[start - 1] == " "


def test_chunk_text_is_the_raw_slice_and_ids_are_stable() -> None:
    pages = [PageText(page=1, text=("Filter inspection is required. " * 30).strip())]
    chunks, meta = build_chunks(_meta(), pages, size=300, overlap=60)
    again, _ = build_chunks(_meta(), pages, size=300, overlap=60)
    assert [c.id for c in chunks] == [c.id for c in again]
    for chunk in chunks:
        assert chunk.text == pages[0].text[chunk.char_start : chunk.char_end]
    assert meta.pages == 1 and meta.chunks == len(chunks) and meta.language == "en"


def test_pages_without_text_are_reported_and_all_empty_is_an_error() -> None:
    pages = [PageText(page=1, text=ENGLISH_PAGE[0] * 2), PageText(page=2, text="  \r\n")]
    _, meta = build_chunks(_meta(), pages, size=300, overlap=60)
    assert meta.empty_pages == [2]
    assert any("no text" in w for w in meta.warnings)
    with pytest.raises(IngestError) as error:
        build_chunks(_meta(), [PageText(page=1, text="")], size=300, overlap=60)
    assert error.value.code == "no_text"


@needs_hebrew
def test_reversed_hebrew_extraction_raises_a_warning() -> None:
    logical = "המסנן החלף כל חמישים שעות עבודה במכונה "
    reversed_text = " ".join(w[::-1] for w in (logical * 8).split())
    _, meta = build_chunks(_meta(), [PageText(page=1, text=reversed_text)], 300, 60)
    assert any("reversed" in w for w in meta.warnings)


def _sleep_forever() -> None:
    import time

    time.sleep(60)


def _boom() -> None:
    raise IngestError("x", "child failure")


def test_isolated_runs_return_errors_and_timeouts_without_killing_the_parent(
    tmp_path: Path,
) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [ENGLISH_PAGE])
    pages = run_isolated(extract_document, str(pdf), 10, timeout=60)
    assert pages[0].page == 1
    with pytest.raises(IngestError) as error:
        run_isolated(_boom, timeout=60)
    assert error.value.code == "x"
    with pytest.raises(IsolatedTimeout):
        run_isolated(_sleep_forever, timeout=1)
