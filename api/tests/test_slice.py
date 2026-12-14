"""The vertical slice: a generated PDF goes in, highlight rectangles on the right page come out.

Embeddings here are fake, so this proves the plumbing and the offsets, not retrieval quality.
"""

from pathlib import Path

import pytest

from app.config import Settings
from app.embed import FakeEmbedder
from app.ingest import build_chunks, extract_document
from app.isolated import run_isolated
from app.limits import BudgetExceeded, RateLimiter, TokenBudget
from app.locate import locate_spans
from app.models import Chunk, DocMeta, Scope
from app.retrieve import Retriever
from app.vectordb import VectorStore
from app.verify import verify_quote
from tests.pdfs import ENGLISH_PAGE, HEBREW_PAGE, NEEDS_HEBREW_FONT, make_pdf

needs_hebrew = pytest.mark.skipif(not NEEDS_HEBREW_FONT, reason="needs macOS Arial for Hebrew")


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def _chunk(text: str, start: int = 0) -> Chunk:
    return Chunk(
        id="x", doc_id="d", workspace_id="w", doc_name="d.pdf", page=1,
        char_start=start, char_end=start + len(text), text=text,
    )  # fmt: skip


def test_exact_quote_survives_smart_quotes_case_and_line_breaks() -> None:
    chunk = _chunk("Replace the filter\r\nelement if the pressure drop exceeds 0.5 bar.", start=100)
    found = verify_quote(
        "REPLACE THE FILTER ELEMENT if the pressure drop exceeds 0.5 bar",
        chunk, fuzzy_threshold=90, min_chars=12,
    )  # fmt: skip
    assert found is not None and found.method == "exact"
    raw = chunk.text[found.char_start - 100 : found.char_end - 100]
    assert raw.startswith("Replace the filter\r\nelement") and raw.endswith("0.5 bar")


def test_fuzzy_quote_tolerates_a_small_extraction_difference() -> None:
    chunk = _chunk("The filter element must be replaced if the pressure drop exceeds 0.5 bar.")
    found = verify_quote(
        "must be replaced if the pressure drop exceeds 0.5 bars", chunk,
        fuzzy_threshold=90, min_chars=12,
    )  # fmt: skip
    assert found is not None and found.method == "fuzzy" and found.score >= 90


def test_invented_or_too_short_quotes_are_rejected() -> None:
    chunk = _chunk("The filter element must be replaced if the pressure drop exceeds 0.5 bar.")
    kwargs = {"fuzzy_threshold": 90, "min_chars": 12}
    assert verify_quote("replace it every week without exception", chunk, **kwargs) is None  # type: ignore[arg-type]
    assert verify_quote("filter", chunk, **kwargs) is None  # type: ignore[arg-type]
    assert verify_quote("x" * 500, chunk, **kwargs) is None  # type: ignore[arg-type]


SAFETY = (
    "The safety valve opens at 11 bar. It is sealed at the factory and must not be adjusted. "
    "Replace fuse F1 if the motor does not start."
)
STORE = "Store the unit at -20 degrees or warmer at all times."
SEAL = "You don't need to replace the rubber seal of the pump every year."
TAIL = "Keep this manual near the machine."


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        (SAFETY, "The safety valve opens at 14 bar."),  # changed number
        (SAFETY, "The safety valve opens at 1"),  # number cut short
        (SAFETY, "Replace fuse F2 if the motor does not start."),  # changed part code
        (SAFETY, "It is sealed at the factory and must be adjusted."),  # lost "not"
        (
            "You may adjust the lower screw while the pump is running.",
            "You may not adjust the lower screw while the pump is running.",
        ),
        (STORE, "Store the unit at 20 degrees or warmer at all times."),  # lost minus sign
        (SEAL, "You do need to replace the rubber seal of the pump every year."),
        ("אין לפתוח את בית המסנן כאשר המערכת בלחץ", "יש לפתוח את בית המסנן כאשר המערכת בלחץ"),
        (
            "שסתום הניקוז נשאר סגור ולא נפתח בזמן שהמשאבה פועלת.",
            "שסתום הניקוז נשאר סגור ונפתח בזמן שהמשאבה פועלת.",
        ),
        (
            "המסנן אינו מיועד לניקוי חוזר ויש להחליף אותו בכל טיפול תקופתי.",
            "המסנן מיועד לניקוי חוזר ויש להחליף אותו בכל טיפול תקופתי.",
        ),
        (
            "לאחר ההפעלה אי אפשר לפתוח את המכסה הקדמי של המכשיר ללא כלי מתאים.",
            "לאחר ההפעלה אפשר לפתוח את המכסה הקדמי של המכשיר ללא כלי מתאים.",
        ),
    ],
)
def test_a_quote_that_changes_a_number_or_a_negation_is_rejected(page: str, quote: str) -> None:
    chunk = _chunk(f"{page} {TAIL}")
    assert verify_quote(quote, chunk, fuzzy_threshold=90, min_chars=12) is None


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        (SAFETY, "The safety valve opens at 11 bars."),
        (SAFETY, "It is sealed at the factroy and must not be adjusted."),
        (
            "Change the oil after 1000 operating hours of the pump.",
            "Change the oil after 1,000 operating hours of the pump.",
        ),
        (
            "The safety valve opens at 11bar and is sealed at the factory.",
            "The safety valve opens at 11 bar and is sealed at the factory.",
        ),
        (
            "The pump cannot run dry for more than 30 seconds at any time.",
            "The pump can not run dry for more than 30 seconds at any time.",
        ),
    ],
)
def test_extraction_noise_around_numbers_and_negations_is_still_accepted(
    page: str, quote: str
) -> None:
    chunk = _chunk(f"{page} {TAIL}")
    assert verify_quote(quote, chunk, fuzzy_threshold=90, min_chars=12) is not None


async def test_pdf_to_highlight_rectangle(
    tmp_path: Path, store: VectorStore, embedder: FakeEmbedder
) -> None:
    pdf = make_pdf(tmp_path / "manual.pdf", [["Cover page of the manual."], ENGLISH_PAGE])
    pages = run_isolated(extract_document, str(pdf), 10, timeout=60)
    meta = DocMeta(doc_id="d1", workspace_id="w1", name="manual.pdf", created_at=0.0)
    chunks, meta = build_chunks(meta, pages, size=900, overlap=130)
    await store.upsert(chunks, await embedder.embed([c.text for c in chunks]))

    settings = _settings()
    budget = TokenBudget(tmp_path / "tokens.json", cap=100)
    retrieval = await Retriever(settings, embedder, store, budget).search(
        ["how often must the air filter be inspected"], Scope(workspace_id="w1")
    )
    top = retrieval.result.hits[0].chunk
    assert top.page == 2
    assert retrieval.gate.status == "off"  # uncalibrated floor: the gate says so

    found = verify_quote(
        "must be inspected every 500 operating hours", top,
        fuzzy_threshold=90, min_chars=12,
    )  # fmt: skip
    assert found is not None
    assert pages[1].text[found.char_start : found.char_end] == (
        "must be inspected every 500 operating hours"
    )

    [rects] = run_isolated(
        locate_spans, str(pdf), [(2, found.char_start, found.char_end)], timeout=60
    )
    assert len(rects) == 1  # one line of text, one rectangle
    rect = rects[0]
    # A4 page, 10 mm margins, first line of text: near the top left, thin, narrower than a page
    assert 0.03 < rect.y < 0.07 and rect.h < 0.03
    assert 0.04 < rect.x < 0.6 and 0.1 < rect.w < 0.7
    assert rect.x + rect.w <= 1.0


def test_a_span_over_two_lines_gives_two_rectangles_in_reading_order(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [ENGLISH_PAGE])
    text = extract_document(str(pdf), 10)[0].text
    start = text.index("every 500")
    end = text.index("bar.") + 4
    rects = locate_spans(str(pdf), [(1, start, end)])[0]
    assert len(rects) == 2 and rects[0].y < rects[1].y


def test_rotated_pages_and_bad_page_numbers_return_no_rectangles(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "r.pdf", [ENGLISH_PAGE], rotate=90)
    assert locate_spans(str(pdf), [(1, 0, 20), (9, 0, 20)]) == [[], []]


@needs_hebrew
def test_hebrew_quote_is_found_and_highlighted_on_the_right_line(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "he.pdf", [HEBREW_PAGE])
    page = extract_document(str(pdf), 10)[0]
    chunk = _chunk(page.text)
    found = verify_quote("אין לפתוח את בית המסנן", chunk, fuzzy_threshold=90, min_chars=12)
    assert found is not None
    last = verify_quote("כאשר המערכת בלחץ", chunk, fuzzy_threshold=90, min_chars=12)
    assert last is not None
    first_rects, last_rects = locate_spans(
        str(pdf), [(1, found.char_start, found.char_end), (1, last.char_start, last.char_end)]
    )
    assert len(first_rects) == 1 and len(last_rects) == 1
    assert 0.06 < first_rects[0].y < 0.11  # the second line of the page
    assert first_rects[0].y == last_rects[0].y
    # Hebrew reads right to left: the logically first words sit to the right of the last ones.
    assert first_rects[0].x > last_rects[0].x


async def test_a_hebrew_question_is_embedded_once_and_cached(
    tmp_path: Path, store: VectorStore, embedder: FakeEmbedder
) -> None:
    retriever = Retriever(_settings(), embedder, store, TokenBudget(tmp_path / "n.json", cap=100))
    for _ in range(3):
        await retriever.search(["כל כמה זמן מחליפים את המסנן"], Scope(workspace_id="w1"))
    assert embedder.calls == 1


def test_gate_uses_a_calibrated_floor_only_when_one_is_set(
    tmp_path: Path, embedder: FakeEmbedder, store: VectorStore
) -> None:
    budget = TokenBudget(tmp_path / "n.json", cap=100)
    off = Retriever(_settings(), embedder, store, budget)._gate(0.4)
    strict = Retriever(_settings(dense_gate_floor=0.7), embedder, store, budget)._gate(0.4)
    assert off.status == "off" and off.floor is None
    assert strict.status == "below_floor" and strict.floor == 0.7


def test_budget_refuses_uploads_over_the_cap_but_never_questions_and_survives_restart(
    tmp_path: Path,
) -> None:
    day = {"value": "2026-12-10"}
    path = tmp_path / "tokens.json"
    budget = TokenBudget(path, cap=10, today=lambda: day["value"])
    budget.charge_ingest(8)
    with pytest.raises(BudgetExceeded):
        budget.charge_ingest(3)
    budget.record_query(5)  # questions are always counted, never refused
    assert budget.used == 13
    assert TokenBudget(path, cap=10, today=lambda: day["value"]).used == 13  # a restart keeps it
    day["value"] = "2026-12-11"
    assert budget.used == 0  # a new day starts empty
    budget.charge_ingest(3)


def test_rate_limiter_allows_a_burst_then_says_how_long_to_wait() -> None:
    clock = {"now": 0.0}
    limiter = RateLimiter(per_minute=60, burst=2, clock=lambda: clock["now"])
    assert limiter.retry_after("ip") == 0.0 and limiter.retry_after("ip") == 0.0
    wait = limiter.retry_after("ip")
    assert 0.9 < wait <= 1.0
    assert limiter.retry_after("other-ip") == 0.0  # keys are independent
    clock["now"] = 1.5
    assert limiter.retry_after("ip") == 0.0  # tokens refill with time
