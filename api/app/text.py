"""Text normalization and tokenization, shared by chunking, sparse search and quote verification.

One normalize function serves all three on purpose. A quote the model copies from a source is
only checked fairly if it is folded exactly the way the source text was folded when indexed.

Offsets are the subtle part. A chunk stores `char_start/char_end` as positions in the raw
page text, because that is the index space pdfium uses to locate characters on the page.
Normalization changes lengths (it drops invisible marks, merges whitespace, de-hyphenates),
so `normalize_with_map` also returns, for every normalized character, the raw index it came
from. Without that map a highlight would drift away from the quote.

Scope: English and Hebrew. Other scripts pass through unchanged.
"""

import re
import unicodedata
from functools import lru_cache
from typing import Literal

# Bidi controls, zero-width characters and soft hyphens that PDFs sprinkle into text.
INVISIBLE = frozenset("­​‌‍‎‏‪‫‬‭‮⁠⁦⁧⁨⁩﻿")

# Curly quotes and dashes become ASCII, because models usually "clean" them when quoting.
PUNCT_MAP = {
    "‘": "'",
    "’": "'",
    "“": '"',
    "”": '"',
    "–": "-",
    "—": "-",
    "־": "-",  # Hebrew maqaf
    "׳": "'",  # geresh
    "״": '"',  # gershayim
}

HEBREW_FINAL_LETTERS = "ךםןףץ"

# A hyphen that ends a line and is followed by a lowercase letter joins a split word.
_LINE_END_HYPHEN = re.compile(r"-[ \t]*\r?\n[ \t]*(?=[a-z])")
_WORD = re.compile(r"[^\W_]+")

Script = Literal["he", "en", "unknown"]


def _is_hebrew_mark(char: str) -> bool:
    """Niqqud and cantillation marks, which most Hebrew text omits."""
    code = ord(char)
    return 0x0591 <= code <= 0x05BD or code in (0x05BF, 0x05C1, 0x05C2, 0x05C4, 0x05C5, 0x05C7)


@lru_cache(maxsize=4096)
def _fold_char(char: str) -> str:
    """Fold one character: ASCII punctuation, NFKC, case, and accents on Latin letters only."""
    char = PUNCT_MAP.get(char, char)
    folded = unicodedata.normalize("NFKC", char).casefold()
    decomposed = unicodedata.normalize("NFKD", folded)
    if decomposed and unicodedata.name(decomposed[0], "").startswith("LATIN"):
        return "".join(c for c in decomposed if not unicodedata.combining(c))
    return folded


def normalize_with_map(raw: str) -> tuple[str, list[int]]:
    """Return the normalized text and, for each of its characters, the raw index it came from."""
    out: list[str] = []
    index_map: list[int] = []
    pending_space: int | None = None
    i = 0
    while i < len(raw):
        char = raw[i]
        if char in INVISIBLE or _is_hebrew_mark(char):
            i += 1
        elif char.isspace():
            pending_space = i if pending_space is None else pending_space
            i += 1
        elif char == "-" and (joined := _LINE_END_HYPHEN.match(raw, i)):
            i = joined.end()  # drop the hyphen and the line break: "ex-\nample" -> "example"
        else:
            if pending_space is not None and out:
                out.append(" ")
                index_map.append(pending_space)
            pending_space = None
            piece = _fold_char(char)
            out.append(piece)
            index_map.extend([i] * len(piece))
            i += 1
    return "".join(out), index_map


def normalize(raw: str) -> str:
    return normalize_with_map(raw)[0]


def words(norm: str) -> list[str]:
    """Letter and digit runs. Expects normalized text."""
    return _WORD.findall(norm)


def grams(norm: str, n: int = 3) -> list[str]:
    """Character n-grams per word, with boundary markers so prefixes and suffixes differ.

    This is what lets a Hebrew search for `בית` find `בבית` ("in the house"): both contain
    the grams `בית` and `ית$`. It needs no language detection and no stemmer.
    """
    out: list[str] = []
    for word in words(norm):
        padded = f"^{word}$"
        if len(padded) <= n:
            out.append(padded)
        else:
            out.extend(padded[i : i + n] for i in range(len(padded) - n + 1))
    return out


def script_of(text: str, min_letters: int = 3) -> Script:
    """Dominant script of a text, from Hebrew and Latin letter counts."""
    hebrew = sum("א" <= c <= "ת" for c in text)
    latin = sum(("a" <= c <= "z") or ("A" <= c <= "Z") for c in text)
    if hebrew + latin < min_letters:
        return "unknown"
    return "he" if hebrew > latin else "en"


def hebrew_order_suspect(norm: str) -> bool:
    """True when Hebrew text looks reversed.

    In correct text a final-form letter (ך ם ן ף ץ) only ends a word. If many Hebrew words
    start with one, the characters were extracted in visual order. This is a heuristic; the
    check needs enough Hebrew words to mean anything.
    """
    hebrew_words = [w for w in words(norm) if len(w) >= 2 and "א" <= w[0] <= "ת"]
    if len(hebrew_words) < 20:
        return False
    starting_final = sum(w[0] in HEBREW_FINAL_LETTERS for w in hebrew_words)
    return starting_final / len(hebrew_words) > 0.1
