"""Text to sparse vectors for Qdrant, in two flavours: whole words and character n-grams.

A sparse vector here is just {token id: weight}. Qdrant stores it and, because the collection
is created with the IDF modifier, multiplies each weight by the token's inverse document
frequency at query time. That makes rare words count more without any stopword list, in any
language.

Token ids use crc32, never Python's `hash()`: `hash()` is salted per process, so ids made
at ingest would not match ids made at query time after a restart.
"""

import zlib
from collections import Counter
from typing import Literal

from qdrant_client import models

from app.text import grams, words

SparseKind = Literal["words", "grams"]

# BM25-style saturation of term frequency, without document-length normalization.
K1 = 1.2


def _tokens(norm: str, kind: SparseKind) -> list[str]:
    return words(norm) if kind == "words" else grams(norm)


def _vector(weights: dict[int, float]) -> models.SparseVector:
    ids = sorted(weights)
    return models.SparseVector(indices=ids, values=[weights[i] for i in ids])


def _accumulate(pairs: list[tuple[str, float]]) -> dict[int, float]:
    weights: dict[int, float] = {}
    for token, weight in pairs:
        token_id = zlib.crc32(token.encode("utf-8"))
        weights[token_id] = weights.get(token_id, 0.0) + weight  # colliding ids are summed
    return weights


def encode_document(norm: str, kind: SparseKind) -> models.SparseVector:
    """Weight each token by saturated term frequency."""
    counts = Counter(_tokens(norm, kind))
    pairs = [(token, tf * (K1 + 1) / (tf + K1)) for token, tf in counts.items()]
    return _vector(_accumulate(pairs))


def encode_query(norms: list[str], kind: SparseKind) -> models.SparseVector:
    """Every distinct token of every query variant counts once."""
    distinct = {token for norm in norms for token in _tokens(norm, kind)}
    return _vector(_accumulate([(token, 1.0) for token in distinct]))
