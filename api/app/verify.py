"""Check that a quote really appears in the passage the model cited.

This is a mechanical check, with no model involved. It proves the quote exists in the
document and tells us exactly where; it does not prove the quote supports the claim written
next to it. The UI therefore says "quote found in the document", never "claim verified".

Both texts go through the same `normalize`, so smart quotes, case, line breaks and ligatures
cannot cause a false rejection. The match position is mapped back to raw page offsets, which
is what the highlight needs.
"""

from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from app.models import Chunk
from app.text import normalize, normalize_with_map


@dataclass(frozen=True)
class Located:
    char_start: int  # offsets into the raw page text, like Chunk.char_start
    char_end: int
    method: Literal["exact", "fuzzy"]
    score: float  # 100 for an exact match


def verify_quote(
    quote: str, chunk: Chunk, *, fuzzy_threshold: float, min_chars: int
) -> Located | None:
    wanted = normalize(quote)
    if len(wanted) < min_chars:
        return None  # too short to prove anything
    haystack, index_map = normalize_with_map(chunk.text)
    if len(wanted) > len(haystack):
        return None

    position = haystack.find(wanted)
    if position != -1:
        return _locate(chunk, index_map, position, position + len(wanted), "exact", 100.0)

    # PDF text can differ from what the model copied by a character or two.
    match = fuzz.partial_ratio_alignment(wanted, haystack)
    if match is not None and match.score >= fuzzy_threshold:
        return _locate(chunk, index_map, match.dest_start, match.dest_end, "fuzzy", match.score)
    return None


def _locate(
    chunk: Chunk,
    index_map: list[int],
    start: int,
    end: int,
    method: Literal["exact", "fuzzy"],
    score: float,
) -> Located | None:
    if end <= start or end > len(index_map):
        return None
    return Located(
        char_start=chunk.char_start + index_map[start],
        char_end=chunk.char_start + index_map[end - 1] + 1,
        method=method,
        score=score,
    )
