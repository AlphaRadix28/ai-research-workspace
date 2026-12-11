"""Atlas hybrid retrieval ($vectorSearch + $search), RRF fusion, and cross-encoder reranking."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
import logging
import threading
from typing import Any, Protocol

from bson.binary import Binary
from pymongo.errors import OperationFailure

from app.config import Settings
from app.db import CHUNKS_TEXT_INDEX_NAME, CHUNKS_VECTOR_INDEX_NAME
from app.schemas import Citation, ResearchMode
from app.services.embeddings import EmbedderProtocol, embed_query_vector

logger = logging.getLogger("workspace.retrieval")

_RERANK_LOCK = threading.Lock()
_RERANK_INSTANCES: dict[str, Any] = {}

CANONICAL_TOGGLES: tuple[str, ...] = ("web", "hn", "se", "arxiv", "reddit")


class RerankerProtocol(Protocol):
    """Protocol for cross-encoder rerankers (allows deterministic test stubs)."""

    def rerank(self, query: str, documents: list[str]) -> list[float]: ...


def _get_cross_encoder(model_name: str) -> Any:
    with _RERANK_LOCK:
        instance = _RERANK_INSTANCES.get(model_name)
        if instance is None:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            instance = TextCrossEncoder(model_name=model_name)
            _RERANK_INSTANCES[model_name] = instance
        return instance


class FastReranker:
    """Thread-safe local fastembed cross-encoder reranker (Research mode only)."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        encoder = _get_cross_encoder(self.model_name)
        with _RERANK_LOCK:
            scores = list(encoder.rerank(query, documents))
        return [float(s) for s in scores]


@dataclass
class RetrievalResult:
    """Retrieved, reranked, and capped chunks mapped to S1..Sk Citations."""

    chunks: list[dict[str, Any]] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    vector_hits: int = 0
    text_hits: int = 0
    reranked: bool = False


def build_vector_search_filter(
    notebook_id: str,
    source_ids: list[str],
    toggles: list[str],
) -> dict[str, Any] | None:
    """Build Atlas $vectorSearch MQL pre-filter, omitting empty OR branches."""
    if not source_ids and not toggles:
        return None

    checked_branch = {"source_id": {"$in": source_ids}} if source_ids else None
    ephemeral_branch = (
        {
            "$and": [
                {"is_ephemeral": {"$eq": True}},
                {"source_type": {"$in": toggles}},
            ]
        }
        if toggles
        else None
    )

    if checked_branch and ephemeral_branch:
        return {
            "$and": [
                {"notebook_id": {"$eq": notebook_id}},
                {"$or": [checked_branch, ephemeral_branch]},
            ]
        }
    if checked_branch:
        return {
            "$and": [
                {"notebook_id": {"$eq": notebook_id}},
                checked_branch,
            ]
        }
    return {
        "$and": [
            {"notebook_id": {"$eq": notebook_id}},
            {"is_ephemeral": {"$eq": True}},
            {"source_type": {"$in": toggles}},
        ]
    }


def build_vector_search_pipeline(
    *,
    notebook_id: str,
    source_ids: list[str],
    toggles: list[str],
    query_vector: Binary | list[float],
    num_candidates: int,
    limit: int,
) -> list[dict[str, Any]]:
    """Construct Atlas $vectorSearch aggregation pipeline."""
    pre_filter = build_vector_search_filter(notebook_id, source_ids, toggles)
    if pre_filter is None:
        return []
    return [
        {
            "$vectorSearch": {
                "index": CHUNKS_VECTOR_INDEX_NAME,
                "path": "embedding",
                "queryVector": query_vector,
                "numCandidates": max(limit, num_candidates),
                "limit": limit,
                "filter": pre_filter,
            }
        },
        {
            "$project": {
                "_id": 1,
                "notebook_id": 1,
                "source_id": 1,
                "source_type": 1,
                "is_ephemeral": 1,
                "locator": 1,
                "title": 1,
                "url": 1,
                "text": 1,
                "text_hash": 1,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]


def build_text_search_pipeline(
    *,
    notebook_id: str,
    source_ids: list[str],
    toggles: list[str],
    query_text: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Construct Atlas $search (chunks_text) compound aggregation pipeline omitting empty branches."""
    if (not source_ids and not toggles) or not query_text.strip():
        return []

    filters: list[dict[str, Any]] = [
        {"equals": {"path": "notebook_id", "value": notebook_id}},
    ]
    if source_ids and toggles:
        filters.append(
            {
                "compound": {
                    "should": [
                        {"in": {"path": "source_id", "value": source_ids}},
                        {
                            "compound": {
                                "filter": [
                                    {"equals": {"path": "is_ephemeral", "value": True}},
                                    {"in": {"path": "source_type", "value": toggles}},
                                ]
                            }
                        },
                    ],
                    "minimumShouldMatch": 1,
                }
            }
        )
    elif source_ids:
        filters.append({"in": {"path": "source_id", "value": source_ids}})
    else:
        filters.append({"equals": {"path": "is_ephemeral", "value": True}})
        filters.append({"in": {"path": "source_type", "value": toggles}})

    return [
        {
            "$search": {
                "index": CHUNKS_TEXT_INDEX_NAME,
                "compound": {
                    "must": [{"text": {"query": query_text, "path": "text"}}],
                    "filter": filters,
                },
            }
        },
        {"$limit": limit},
        {
            "$project": {
                "_id": 1,
                "notebook_id": 1,
                "source_id": 1,
                "source_type": 1,
                "is_ephemeral": 1,
                "locator": 1,
                "title": 1,
                "url": 1,
                "text": 1,
                "text_hash": 1,
                "score": {"$meta": "searchScore"},
            }
        },
    ]


def fuse_ranked_lists(
    lists: list[list[dict[str, Any]]],
    *,
    rrf_k: int,
) -> list[dict[str, Any]]:
    """Fuse multiple ranked candidate lists via RRF (1/(k+rank)) and dedupe on text_hash."""
    k = max(1, rrf_k)
    by_hash: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = defaultdict(float)

    for list_idx, docs in enumerate(lists):
        for rank, doc in enumerate(docs, start=1):
            dedupe_key = str(doc.get("text_hash") or doc.get("_id") or f"l{list_idx}:{rank}")
            scores[dedupe_key] += 1.0 / float(k + rank)
            if dedupe_key not in by_hash:
                by_hash[dedupe_key] = dict(doc)

    fused = []
    for key, doc in by_hash.items():
        doc_copy = dict(doc)
        doc_copy["rrf_score"] = scores[key]
        fused.append(doc_copy)

    fused.sort(key=lambda d: float(d.get("rrf_score", 0.0)), reverse=True)
    return fused


def fuse_rrf_and_dedupe(
    vector_docs: list[dict[str, Any]],
    text_docs: list[dict[str, Any]],
    *,
    rrf_k: int,
) -> list[dict[str, Any]]:
    """Fuse vector and full-text lists via Reciprocal Rank Fusion and dedupe on text_hash."""
    return fuse_ranked_lists([vector_docs, text_docs], rrf_k=rrf_k)


def select_top_with_source_cap_and_backfill(
    candidates: list[dict[str, Any]],
    *,
    top_k: int,
    max_per_source: int,
) -> list[dict[str, Any]]:
    """Select up to top_k chunks capping max_per_source first, then backfilling remaining slots."""
    if top_k <= 0 or not candidates:
        return []
    cap = max(1, max_per_source)
    counts: dict[str, int] = defaultdict(int)
    selected: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []

    for doc in candidates:
        sid = str(doc.get("source_id") or "")
        if counts[sid] < cap:
            counts[sid] += 1
            selected.append(doc)
            if len(selected) >= top_k:
                return selected
        else:
            overflow.append(doc)

    for doc in overflow:
        selected.append(doc)
        if len(selected) >= top_k:
            break
    return selected


def chunk_to_citation(sid: str, doc: dict[str, Any]) -> Citation:
    """Convert a retrieved chunk document into a self-contained Citation."""
    return Citation(
        sid=sid,
        source_type=str(doc.get("source_type") or "text"),
        title=str(doc.get("title") or "Untitled source"),
        url=doc.get("url"),
        locator=dict(doc.get("locator") or {}),
        text=str(doc.get("text") or ""),
    )


async def _run_aggregate(db: Any, pipeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not pipeline:
        return []
    cursor = await db["chunks"].aggregate(pipeline)
    return await cursor.to_list(length=None)


async def retrieve_hybrid_chunks(
    *,
    db: Any,
    settings: Settings,
    notebook_id: str,
    query: str,
    source_ids: list[str],
    toggles: list[str],
    mode: ResearchMode,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    extra_lists: list[list[dict[str, Any]]] | None = None,
) -> RetrievalResult:
    """Run Atlas $vectorSearch + $search, merge live ranked lists via RRF, rerank, and cap."""
    clean_sources = list(dict.fromkeys(s.strip() for s in source_ids if s and s.strip()))
    clean_toggles = list(dict.fromkeys(t.strip().lower() for t in toggles if t and t.strip()))
    in_memory_lists = [lst for lst in (extra_lists or []) if lst]
    if not clean_sources and not clean_toggles and not in_memory_lists:
        return RetrievalResult()

    candidate_limit = max(settings.retrieval_top_k, settings.rerank_candidates)
    warnings: list[str] = []
    vector_docs: list[dict[str, Any]] = []
    text_docs: list[dict[str, Any]] = []

    if clean_sources or clean_toggles:
        query_vec = await embed_query_vector(query, settings, embedder=embedder)

        vector_pipeline = build_vector_search_pipeline(
            notebook_id=notebook_id,
            source_ids=clean_sources,
            toggles=clean_toggles,
            query_vector=query_vec,
            num_candidates=max(100, candidate_limit * 3),
            limit=candidate_limit,
        )
        text_pipeline = build_text_search_pipeline(
            notebook_id=notebook_id,
            source_ids=clean_sources,
            toggles=clean_toggles,
            query_text=query,
            limit=candidate_limit,
        )

        vec_res, txt_res = await asyncio.gather(
            _run_aggregate(db, vector_pipeline),
            _run_aggregate(db, text_pipeline),
            return_exceptions=True,
        )

        if isinstance(vec_res, OperationFailure):
            warnings.append("Atlas vector search unavailable; falling back to keyword search.")
            logger.warning("Atlas $vectorSearch failed for notebook %s: %s", notebook_id, vec_res)
        elif isinstance(vec_res, Exception):
            raise vec_res
        else:
            vector_docs = vec_res

        if isinstance(txt_res, OperationFailure):
            warnings.append("Atlas full-text search unavailable; using vector results only.")
            logger.warning("Atlas $search failed for notebook %s: %s", notebook_id, txt_res)
        elif isinstance(txt_res, Exception):
            raise txt_res
        else:
            text_docs = txt_res

    fused = fuse_ranked_lists(
        [vector_docs, text_docs, *in_memory_lists],
        rrf_k=settings.rrf_k,
    )
    if not fused:
        return RetrievalResult(
            chunks=[],
            citations=[],
            warnings=warnings,
            vector_hits=len(vector_docs),
            text_hits=len(text_docs),
            reranked=False,
        )

    reranked = False
    ranked = fused
    if mode == "research" and len(fused) > 1:
        head = fused[: settings.rerank_candidates]
        tail = fused[settings.rerank_candidates :]
        active_reranker = reranker or FastReranker(settings.rerank_model)
        try:
            scores = await asyncio.to_thread(
                active_reranker.rerank,
                query,
                [str(d.get("text") or "") for d in head],
            )
            if len(scores) == len(head):
                for doc, score in zip(head, scores):
                    doc["rerank_score"] = float(score)
                head.sort(key=lambda d: float(d.get("rerank_score", 0.0)), reverse=True)
                ranked = [*head, *tail]
                reranked = True
        except Exception as exc:
            logger.warning("Cross-encoder rerank failed; falling back to RRF order: %s", exc)
            warnings.append("Cross-encoder reranker unavailable; used RRF order.")

    selected = select_top_with_source_cap_and_backfill(
        ranked,
        top_k=settings.retrieval_top_k,
        max_per_source=settings.max_chunks_per_source,
    )
    citations = [chunk_to_citation(f"S{idx}", doc) for idx, doc in enumerate(selected, start=1)]
    return RetrievalResult(
        chunks=selected,
        citations=citations,
        warnings=warnings,
        vector_hits=len(vector_docs),
        text_hits=len(text_docs),
        reranked=reranked,
    )
