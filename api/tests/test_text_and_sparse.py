"""Normalization keeps an exact map back to raw offsets, and sparse ids are stable."""

import subprocess
import sys

from app.sparse import encode_document, encode_query
from app.text import (
    grams,
    hebrew_order_suspect,
    normalize,
    normalize_with_map,
    script_of,
    words,
)


def _raw_slice(raw: str, norm: str, index_map: list[int], needle: str) -> str:
    """The raw text that a normalized `needle` maps back to."""
    start = norm.index(needle)
    end = start + len(needle)
    return raw[index_map[start] : index_map[end - 1] + 1]


def test_index_map_points_back_into_raw_text() -> None:
    raw = "The  \r\n  Filter­ is “clean” every 500 hours."
    norm, index_map = normalize_with_map(raw)
    assert norm == 'the filter is "clean" every 500 hours.'
    assert len(norm) == len(index_map)
    assert _raw_slice(raw, norm, index_map, "every 500") == "every 500"
    assert _raw_slice(raw, norm, index_map, "filter") == "Filter"


def test_line_end_hyphen_joins_the_word_and_the_map_still_works() -> None:
    raw = "Replace the com-\r\npressed air filter."
    norm, index_map = normalize_with_map(raw)
    assert "compressed air" in norm
    assert _raw_slice(raw, norm, index_map, "compressed") == "com-\r\npressed"


def test_a_real_hyphen_before_a_capital_or_digit_is_kept() -> None:
    assert normalize("UM-100370 and Well-\nKnown") == "um-100370 and well- known"


def test_ligatures_expand_and_map_to_one_raw_character() -> None:
    raw = "oﬃce"
    norm, index_map = normalize_with_map(raw)
    assert norm == "office"
    assert index_map == [0, 1, 1, 1, 2, 3]  # the ligature is raw index 1, three letters


def test_hebrew_niqqud_and_bidi_marks_are_dropped_final_letters_kept() -> None:
    assert normalize("שָׁלוֹם‏ עוֹלָם") == "שלום עולם"


def test_latin_accents_fold_but_hebrew_letters_are_untouched() -> None:
    assert normalize("Café résumé") == "cafe resume"
    assert normalize("בית") == "בית"


def test_words_and_grams_for_hebrew_prefixes() -> None:
    assert words("בבית הגדול, 500!") == ["בבית", "הגדול", "500"]
    # a search for "בית" shares the grams `בית` and `ית$` with "בבית" (in the house)
    assert {"בית", "ית$"} <= set(grams("בבית"))
    assert set(grams("בית")) & set(grams("בבית"))


def test_short_words_still_produce_a_gram() -> None:
    assert grams("a") == ["^a$"]


def test_script_of_picks_the_dominant_script() -> None:
    assert script_of("How often?") == "en"
    assert script_of("כל כמה זמן מחליפים?") == "he"
    assert script_of("12 ?") == "unknown"


def test_reversed_hebrew_is_detected_and_correct_hebrew_is_not() -> None:
    correct = " ".join(["המסנן החלף כל חמישים שעות עבודה במכונה"] * 5)
    reversed_text = " ".join(w[::-1] for w in correct.split())
    assert not hebrew_order_suspect(normalize(correct))
    assert hebrew_order_suspect(normalize(reversed_text))


def test_sparse_vectors_sum_duplicates_and_sort_indices() -> None:
    vector = encode_document("filter filter air", "words")
    assert vector.indices == sorted(vector.indices)
    assert len(vector.indices) == 2
    twice, once = sorted(vector.values, reverse=True)
    assert twice > once  # saturated: more than once, but less than double


def test_query_tokens_count_once_across_variants() -> None:
    vector = encode_query(["air filter", "filter מסנן"], "words")
    assert len(vector.indices) == 3
    assert set(vector.values) == {1.0}


def test_token_ids_are_stable_across_processes() -> None:
    """Python's hash() is salted per process; crc32 must not be."""
    code = "from app.sparse import encode_query; print(encode_query(['filter'], 'words').indices)"
    runs = {
        subprocess.run(  # noqa: S603
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        ).stdout
        for _ in range(2)
    }
    assert len(runs) == 1
