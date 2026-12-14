"""Find the passages that may answer a question, and decide whether any is close enough.

The gate looks at the best dense cosine similarity, not the fused score. Its floor is a
setting, empty until someone measures it on real documents: a guessed number looks
authoritative and is not (a placeholder floor that never fires is worse than none).
While it is empty the gate is "off" and /health says so.
"""

from collections import OrderedDict
from collections.abc import Sequence

from app.config import Settings
from app.embed import Embedder, estimate_tokens
from app.limits import TokenBudget
from app.models import Chunk, Gate, Retrieval, Scope
from app.vectordb import VectorStore

CACHE_SIZE = 256


class Retriever:
    def __init__(
        self, settings: Settings, embedder: Embedder, store: VectorStore, budget: TokenBudget
    ) -> None:
        self._settings = settings
        self._embedder = embedder
        self._store = store
        self._budget = budget
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    async def page_chunks(self, scope: Scope, places: Sequence[tuple[str, int]]) -> list[Chunk]:
        return await self._store.page_chunks(scope, places)

    async def search(
        self,
        texts: Sequence[str],
        scope: Scope,
        legs: Sequence[str] | None = None,
        k: int | None = None,
    ) -> Retrieval:
        """`texts[0]` is the standalone question. Further texts (a translation) feed only the
        lexical legs, because the dense vector of the original already crosses languages.
        `legs` overrides the configured legs, which is how the eval runs its ablation."""
        dense = await self._embed_question(texts[0])
        s = self._settings
        result = await self._store.search(
            dense,
            texts,
            scope,
            k=k or s.top_k,
            prefetch_limit=s.prefetch_limit,
            legs=legs or s.hybrid_legs,
            weights=s.rrf_weights,
        )
        return Retrieval(result=result, gate=self._gate(result.dense_top))

    async def _embed_question(self, text: str) -> list[float]:
        if text in self._cache:
            self._cache.move_to_end(text)
            return self._cache[text]
        vector = (await self._embedder.embed([text], query=True))[0]
        self._budget.record_query(estimate_tokens([text]))
        self._cache[text] = vector
        if len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return vector

    def _gate(self, dense_top: float | None) -> Gate:
        floor = self._settings.dense_gate_floor
        if dense_top is None:
            return Gate(status="no_results", score=None, floor=floor)
        if floor is None:
            return Gate(status="off", score=dense_top, floor=None)
        status = "pass" if dense_top >= floor else "below_floor"
        return Gate(status=status, score=dense_top, floor=floor)
