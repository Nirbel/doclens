"""Turn a span of page text into rectangles on the rendered page, for the highlight.

pdfium reports where every character sits on the page. Characters on one line are merged into
one rectangle, and coordinates are returned as fractions of the page so the viewer can scale
them to any zoom. Runs in a child process like extraction (see isolated.py).

Limit: pages with a /Rotate entry return no rectangles. The viewer then jumps to the page
without drawing a highlight. Add the rotation transform when a real document needs it.
"""

import pypdfium2 as pdfium

from app.isolated import run_isolated_async
from app.models import Rect

Span = tuple[int, int, int]  # page (1-based), char_start, char_end


def locate_spans(pdf_path: str, spans: list[Span]) -> list[list[Rect]]:
    """One list of rectangles per span, in the same order. Runs in a child process."""
    document = pdfium.PdfDocument(pdf_path)
    try:
        return [_rects_for_span(document, page, start, end) for page, start, end in spans]
    finally:
        document.close()


def _rects_for_span(
    document: pdfium.PdfDocument, page_number: int, start: int, end: int
) -> list[Rect]:
    if not 1 <= page_number <= len(document):
        return []
    page = document[page_number - 1]
    if page.get_rotation() != 0:
        return []
    # get_bbox is the real page extent; get_cropbox falls back to US Letter without a CropBox.
    left, bottom, right, top = page.get_bbox()
    width, height = right - left, top - bottom
    text_page = page.get_textpage()

    lines: list[list[float]] = []  # each is [x0, y0, x1, y1] in PDF points, y up
    for index in range(max(start, 0), min(end, text_page.count_chars())):
        x0, b, r, t = text_page.get_charbox(index)
        if r <= x0 or t <= b:  # whitespace and line breaks have no area
            continue
        middle = (b + t) / 2
        line = lines[-1] if lines else None
        if line is not None and line[1] <= middle <= line[3]:
            line[0], line[1], line[2], line[3] = (
                min(line[0], x0),
                min(line[1], b),
                max(line[2], r),
                max(line[3], t),
            )
        else:
            lines.append([x0, b, r, t])

    return [
        Rect(
            x=round((x0 - left) / width, 4),
            y=round((top - y1) / height, 4),
            w=round((x1 - x0) / width, 4),
            h=round((y1 - y0) / height, 4),
        )
        for x0, y0, x1, y1 in lines
    ]


async def locate_spans_async(pdf_path: str, spans: list[Span], timeout: float) -> list[list[Rect]]:
    if not spans:
        return []
    return await run_isolated_async(locate_spans, pdf_path, spans, timeout=timeout)  # type: ignore[no-any-return]
