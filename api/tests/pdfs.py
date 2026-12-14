"""Generate small PDFs for tests, so no sample file has to be downloaded.

Hebrew PDFs store glyphs in visual order (left to right as drawn). `visual_hebrew` reproduces
that by reversing the words of a logical line and the letters of each Hebrew word, which is
what real PDF producers write into the content stream.
"""

from pathlib import Path

import pypdfium2 as pdfium
from fpdf import FPDF
from PIL import Image, ImageDraw

HEBREW_FONT = Path("/System/Library/Fonts/Supplemental/Arial.ttf")


def visual_hebrew(logical: str) -> str:
    words = []
    for word in logical.split(" "):
        is_hebrew = any("א" <= c <= "ת" for c in word)
        words.append(word[::-1] if is_hebrew else word)
    return " ".join(reversed(words))


def make_pdf(path: Path, pages: list[list[str]], rotate: int = 0) -> Path:
    """One page per entry; each entry is a list of lines. Lines with Hebrew need HEBREW_FONT."""
    pdf = FPDF()
    pdf.add_font("Arial", fname=str(HEBREW_FONT)) if HEBREW_FONT.exists() else None
    for lines in pages:
        pdf.add_page()
        pdf.set_font("Arial" if HEBREW_FONT.exists() else "Helvetica", size=12)
        for line in lines:
            has_hebrew = any("א" <= c <= "ת" for c in line)
            pdf.cell(
                0, 8, visual_hebrew(line) if has_hebrew else line, new_x="LMARGIN", new_y="NEXT"
            )
    pdf.output(str(path))
    if rotate:  # a real /Rotate entry, written by pdfium itself
        document = pdfium.PdfDocument(str(path))
        for page in document:
            page.set_rotation(rotate)
        document.save(str(path))
        document.close()
    return path


ENGLISH_PAGE = [
    "The compressed air filter must be inspected every 500 operating hours.",
    "Replace the filter element if the pressure drop exceeds 0.5 bar.",
    "Never open the filter housing while the system is under pressure.",
]

HEBREW_PAGE = [
    "המסנן מוחלף כל חמש מאות שעות עבודה.",
    "אין לפתוח את בית המסנן כאשר המערכת בלחץ.",
    "יש להחליף את המסנן אם הלחץ גבוה מ 0.5 בר ולבדוק Filter שנתי.",
]

NEEDS_HEBREW_FONT = HEBREW_FONT.exists()


def make_picture_pdf(path: Path, extra_drawings: int = 0) -> Path:
    """Four pages: 1 text only, 2 a table (a few dozen lines), 3 a drawing made of vector
    lines, 4 text with a raster picture. Pages 3 and 4 are the ones holding a picture."""
    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    pdf.add_page()
    pdf.cell(
        0, 8, "Page one has only running text and no picture at all.", new_x="LMARGIN", new_y="NEXT"
    )
    pdf.add_page()  # a table: 5 rows and 3 columns of lines
    for row in range(6):
        pdf.line(20, 30 + row * 10, 190, 30 + row * 10)
    for column in range(4):
        pdf.line(20 + column * 56, 30, 20 + column * 56, 80)
    pdf.cell(0, 8, "Problem Cause Remedy", new_x="LMARGIN", new_y="NEXT")
    pdf.add_page()  # a drawing: a grid of many short strokes
    for i in range(30):
        for j in range(30):
            pdf.line(15 + i * 6, 30 + j * 6, 18 + i * 6, 33 + j * 6)
    pdf.cell(0, 8, "Figure 2 shows the supply line.", new_x="LMARGIN", new_y="NEXT")
    pdf.add_page()  # a raster picture
    picture = Image.new("RGB", (600, 400), "white")
    ImageDraw.Draw(picture).rectangle((40, 40, 560, 360), outline="black", width=4)
    pdf.cell(0, 8, "Figure 3 shows the control panel.", new_x="LMARGIN", new_y="NEXT")
    pdf.image(picture, x=20, y=40, w=160)
    for _ in range(extra_drawings):  # more drawing pages after page 4
        pdf.add_page()
        for i in range(30):
            for j in range(30):
                pdf.line(15 + i * 6, 30 + j * 6, 18 + i * 6, 33 + j * 6)
    pdf.output(str(path))
    return path
