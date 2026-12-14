"""Everything that talks to Qdrant lives here.

One collection holds every document. A point carries three vectors:
  dense   the Gemini embedding (meaning, works across languages)
  words   sparse, whole words (exact terms, names, codes)
  grams   sparse, character trigrams (survives Hebrew prefixes and inflection)
and a payload (workspace, document, page, offsets, text, expiry). Multi-tenancy is a payload
filter, not a collection per user.

A search runs Qdrant's own hybrid query (each leg prefetched under the same filter, then
reciprocal-rank fusion). It also runs each leg alone so the Inspector can show where a
passage ranked on every leg, and so the abstain gate has a real cosine similarity: fused
RRF scores are based on rank and cannot be compared against a threshold.
"""

import asyncio
import re
import warnings
from collections.abc import Sequence
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.models import PUBLIC_WORKSPACE, Chunk, Hit, LegScore, Scope, SearchResult
from app.sparse import SparseKind, encode_document, encode_query
from app.text import normalize

SPARSE_KINDS: tuple[SparseKind, ...] = ("words", "grams")


def collection_name(prefix: str, model_id: str, dimensions: int) -> str:
    """Include the model and size so vectors from different models can never mix."""
    slug = re.sub(r"[^a-z0-9-]+", "-", model_id.lower())
    return f"{prefix}doclens_{slug}_{dimensions}"


def build_filter(scope: Scope, *, exclude_ids: Sequence[str] = ()) -> models.Filter:
    must: list[models.Condition] = [
        models.FieldCondition(
            key="workspace_id", match=models.MatchAny(any=[scope.workspace_id, PUBLIC_WORKSPACE])
        )
    ]
    if scope.doc_ids:
        must.append(models.FieldCondition(key="doc_id", match=models.MatchAny(any=scope.doc_ids)))
    if scope.page_min is not None or scope.page_max is not None:
        page_range = models.Range(gte=scope.page_min, lte=scope.page_max)
        must.append(models.FieldCondition(key="page", range=page_range))
    must_not: list[models.Condition] = (
        [models.HasIdCondition(has_id=list(exclude_ids))] if exclude_ids else []
    )
    return models.Filter(must=must, must_not=must_not or None)


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str, dimensions: int) -> None:
        self.client = client
        self.collection = collection
        self.dimensions = dimensions

    async def ensure_collection(self) -> None:
        if await self.client.collection_exists(self.collection):
            return
        await self.client.create_collection(
            self.collection,
            vectors_config={
                "dense": models.VectorParams(size=self.dimensions, distance=models.Distance.COSINE)
            },
            # IDF is applied by Qdrant at query time, so rare tokens weigh more in any language.
            sparse_vectors_config={
                kind: models.SparseVectorParams(modifier=models.Modifier.IDF)
                for kind in SPARSE_KINDS
            },
        )
        indexes = {
            "workspace_id": models.PayloadSchemaType.KEYWORD,
            "doc_id": models.PayloadSchemaType.KEYWORD,
            "page": models.PayloadSchemaType.INTEGER,
            "expires_at": models.PayloadSchemaType.FLOAT,
        }
        with warnings.catch_warnings():
            # Embedded Qdrant ignores payload indexes and warns; a server uses them.
            warnings.filterwarnings("ignore", message="Payload indexes have no effect")
            for field, schema in indexes.items():
                await self.client.create_payload_index(self.collection, field, field_schema=schema)

    async def upsert(self, chunks: Sequence[Chunk], dense: Sequence[Sequence[float]]) -> None:
        points = []
        for chunk, vector in zip(chunks, dense, strict=True):
            norm = normalize(chunk.text)
            points.append(
                models.PointStruct(
                    id=chunk.id,
                    vector={
                        "dense": list(vector),
                        "words": encode_document(norm, "words"),
                        "grams": encode_document(norm, "grams"),
                    },
                    payload=chunk.model_dump(),
                )
            )
        for start in range(0, len(points), 64):  # keep each request small
            await self.client.upsert(self.collection, points=points[start : start + 64])

    async def search(
        self,
        dense: Sequence[float],
        texts: Sequence[str],
        scope: Scope,
        *,
        k: int,
        prefetch_limit: int,
        legs: Sequence[str],
        weights: dict[str, float],
    ) -> SearchResult:
        flt = build_filter(scope)
        queries = self._leg_queries(dense, texts, legs)
        fused_task = self._fused(queries, flt, k, prefetch_limit, weights)
        leg_tasks = [self._leg(name, query, flt, prefetch_limit) for name, query in queries.items()]
        fused, leg_results = await asyncio.gather(fused_task, asyncio.gather(*leg_tasks))
        leg_by_name = dict(zip(queries, leg_results, strict=True))

        hits = [
            Hit(
                chunk=Chunk.model_validate(point.payload),
                score=point.score,
                legs={
                    name: LegScore(rank=ranked[str(point.id)][0], score=ranked[str(point.id)][1])
                    for name, ranked in leg_by_name.items()
                    if str(point.id) in ranked
                },
            )
            for point in fused
        ]
        dense_ranked = leg_by_name.get("dense", {})
        dense_top = max((score for _, score in dense_ranked.values()), default=None)
        trace: dict[str, object] = {
            "filter": flt.model_dump(exclude_none=True),
            "legs": list(queries),
            "weights": {name: weights.get(name, 1.0) for name in queries},
            "prefetch_limit": prefetch_limit,
        }
        return SearchResult(hits=hits, dense_top=dense_top, trace=trace)

    def _leg_queries(
        self, dense: Sequence[float], texts: Sequence[str], legs: Sequence[str]
    ) -> dict[str, Any]:
        norms = [normalize(text) for text in texts]
        queries: dict[str, Any] = {}
        for leg in legs:
            if leg == "dense":
                queries[leg] = list(dense)
            elif leg in SPARSE_KINDS:
                vector = encode_query(norms, leg)
                if vector.indices:  # Qdrant rejects an empty sparse query
                    queries[leg] = vector
        return queries

    async def _fused(
        self,
        queries: dict[str, Any],
        flt: models.Filter,
        k: int,
        limit: int,
        weights: dict[str, float],
    ) -> list[models.ScoredPoint]:
        prefetch = [
            models.Prefetch(query=query, using=name, limit=limit, filter=flt)
            for name, query in queries.items()
        ]
        rrf = models.Rrf(weights=[weights.get(name, 1.0) for name in queries])
        response = await self.client.query_points(
            self.collection,
            prefetch=prefetch,
            query=models.RrfQuery(rrf=rrf),
            limit=k,
            with_payload=True,
        )
        return response.points

    async def _leg(
        self, name: str, query: Any, flt: models.Filter, limit: int
    ) -> dict[str, tuple[int, float]]:
        response = await self.client.query_points(
            self.collection, query=query, using=name, query_filter=flt, limit=limit
        )
        return {str(p.id): (rank, p.score) for rank, p in enumerate(response.points, start=1)}

    async def similar(self, chunk_id: str, scope: Scope, k: int) -> list[Chunk]:
        """Passages nearest to an existing one, across every document the scope allows."""
        # The source must itself be visible to the caller, or its vector would leak through
        # the ranking of the results.
        found = await self.client.retrieve(self.collection, ids=[chunk_id], with_payload=True)
        if not found or found[0].payload is None:
            return []
        if found[0].payload.get("workspace_id") not in (scope.workspace_id, PUBLIC_WORKSPACE):
            return []
        response = await self.client.query_points(
            self.collection,
            query=models.RecommendQuery(recommend=models.RecommendInput(positive=[chunk_id])),
            using="dense",
            query_filter=build_filter(scope, exclude_ids=[chunk_id]),
            limit=k,
            with_payload=True,
        )
        return [Chunk.model_validate(p.payload) for p in response.points]

    async def page_chunks(self, scope: Scope, places: Sequence[tuple[str, int]]) -> list[Chunk]:
        """Every passage of the given (document, page) pairs that the scope allows, page by page
        in reading order. Chunking can cut a table row or a numbered list in two; this puts the
        pieces back together."""
        if not places:
            return []
        flt = build_filter(scope)
        pairs = [
            models.Filter(
                must=[
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    models.FieldCondition(key="page", match=models.MatchValue(value=page)),
                ]
            )
            for doc_id, page in places
        ]
        flt.must = [*(flt.must or []), models.Filter(should=list(pairs))]
        points, _ = await self.client.scroll(
            self.collection, scroll_filter=flt, limit=64 * len(places), with_payload=True
        )
        chunks = [Chunk.model_validate(p.payload) for p in points]
        order = {place: i for i, place in enumerate(places)}
        return sorted(chunks, key=lambda c: (order[(c.doc_id, c.page)], c.char_start))

    async def delete_doc(self, doc_id: str) -> None:
        selector = models.FilterSelector(
            filter=models.Filter(
                must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]
            )
        )
        await self.client.delete(self.collection, points_selector=selector)

    async def delete_expired(self, now: float) -> None:
        """Remove every point whose expiry has passed, including ones no longer tracked on disk."""
        selector = models.FilterSelector(
            filter=models.Filter(
                must=[models.FieldCondition(key="expires_at", range=models.Range(lt=now))]
            )
        )
        await self.client.delete(self.collection, points_selector=selector)

    async def count(self, doc_id: str) -> int:
        flt = models.Filter(
            must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]
        )
        return (await self.client.count(self.collection, count_filter=flt, exact=True)).count
