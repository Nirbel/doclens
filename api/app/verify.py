"""Check that a quote really appears in the passage the model cited.

This is a mechanical check, with no model involved. It proves the quote exists in the
document and tells us exactly where; it does not prove the quote supports the claim written
next to it. The UI therefore says "quote found in the document", never "claim verified".

Both texts go through the same `normalize`, so smart quotes, case, line breaks and ligatures
cannot cause a false rejection. The match position is mapped back to raw page offsets, which
is what the highlight needs.

A match may differ from the page by a little extraction noise, but never in a number or a
negation: one digit or one "not" is a tiny share of the characters and reverses the meaning.
"""

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from app.models import Chunk
from app.text import normalize, normalize_with_map

# Part codes ("f2"), numbers with their sign, and words.
_TOKEN = re.compile(r"[^\W\d_]+\d[^\W_]*|(?:(?<![^\W_])-)?\d+(?:[.,]\d+)*|[^\W\d_]+")
# Hebrew negations take attached prefixes ("ולא", "שאין"), and "אין" inflects ("אינו").
_NEGATION = re.compile(
    r"(not|no|never|none|nor|neither|nothing|nobody|nowhere|without|except|unless)"
    r"|cannot|[והשכמבל]{0,3}(?:(לא|אי|אל|בלי|ללא|אסור|בלתי|למעט)"
    r"|(אין|אינ(?:ו|ה|ם|ן|י|ך|כם|כן|ני|נו|נה|נם|נן)))"
)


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

    method: Literal["exact", "fuzzy"] = "exact"
    score = 100.0
    start = haystack.find(wanted)
    end = start + len(wanted)
    if start == -1:
        # PDF text can differ from what the model copied by a character or two.
        match = fuzz.partial_ratio_alignment(wanted, haystack)
        if match is None or match.score < fuzzy_threshold:
            return None
        method, score = "fuzzy", match.score
        start, end = match.dest_start, match.dest_end

    # Whole words of the page: a match can start or stop inside one ("at 1" in "at 11").
    first = haystack.rfind(" ", 0, start + 1) + 1
    last = haystack.find(" ", end - 1)
    if _facts(wanted) != _facts(haystack[first : last if last != -1 else len(haystack)]):
        return None
    return _locate(chunk, index_map, start, end, method, score)


def _facts(text: str) -> list[str]:
    """The words a quote may not change: anything with a digit, and negations, in order."""
    facts = []
    for token in _TOKEN.findall(text.replace("n't", " not")):
        if any(char.isdigit() for char in token):
            facts.append(re.sub(r",(?=\d{3}(?!\d))", "", token))  # "1,000" is "1000"
        elif negation := _NEGATION.fullmatch(token):
            # "cannot" counts as "not", and every form of "אין" as "אין".
            facts.append(negation[1] or negation[2] or ("אין" if negation[3] else "not"))
    return facts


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
