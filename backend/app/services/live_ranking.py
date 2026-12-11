"""In-memory live chunk pre-filtering, BM25 + cosine ranking, and ephemeral TTL saving."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
import hashlib
import logging
import math
import re
from typing import Any
from uuid import uuid4

import numpy as np
from pymongo import UpdateOne

from app.config import Settings
from app.schemas import normalize_locator, utc_now
from app.services.embeddings import (
    EmbedderProtocol,
    FastEmbedder,
    embed_query_vector,
    pack_vector,
    text_sha256,
    unpack_vector,
)
from app.services.fetchers import LiveDocument
from app.services.ingest import chunk_text

logger = logging.getLogger("workspace.live_ranking")

_WORD_RE = re.compile(r"[a-z0-9]{2,}")


@dataclass
class LiveRankedResult:
    """In-memory ranked live chunk lists ready for RRF fusion and background save."""

    vector_ranked: list[dict[str, Any]] = field(default_factory=list)
    bm25_ranked: list[dict[str, Any]] = field(default_factory=list)
    persist_chunks: list[dict[str, Any]] = field(default_factory=list)


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def bm25_scores(query: str, documents: list[str], *, k1: float = 1.5, b: float = 0.75) -> list[float]:
    """Compute pure-Python BM25 relevance scores over a small in-memory candidate list."""
    if not documents:
        return []
    q_terms = list(dict.fromkeys(_tokenize(query)))
    if not q_terms:
        return [0.0 for _ in documents]

    tokenized_docs = [_tokenize(doc) for doc in documents]
    n_docs = len(tokenized_docs)
    avgdl = sum(len(t) for t in tokenized_docs) / max(1, n_docs)

    doc_freqs: Counter[str] = Counter()
    term_counts: list[Counter[str]] = []
    for tokens in tokenized_docs:
        counts = Counter(tokens)
        term_counts.append(counts)
        for term in q_terms:
            if counts[term] > 0:
                doc_freqs[term] += 1

    scores: list[float] = []
    for tokens, counts in zip(tokenized_docs, term_counts):
        dl = len(tokens)
        score = 0.0
        for term in q_terms:
            tf = counts[term]
            if tf == 0:
                continue
            df = doc_freqs[term]
            idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
            denom = tf + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))
            score += idf * ((tf * (k1 + 1.0)) / max(1e-9, denom))
        scores.append(score)
    return scores


def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


async def prepare_and_rank_live_chunks(
    *,
    docs: list[LiveDocument],
    notebook_id: str,
    query: str,
    settings: Settings,
    embedder: EmbedderProtocol | None = None,
) -> LiveRankedResult:
    """Chunk live docs, keyword prefilter <= MAX_NEW_CHUNKS, embed locally, rank BM25+cosine."""
    if not docs:
        return LiveRankedResult()

    candidates: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for doc in docs:
        src_key_seed = f"{doc.source_type}:{doc.url or doc.title}"
        src_digest = hashlib.sha256(src_key_seed.encode("utf-8")).hexdigest()[:12]
        source_id = f"live:{doc.source_type}:{src_digest}"
        pieces = chunk_text(
            doc.text,
            chunk_tokens=settings.chunk_tokens,
            chunk_overlap=settings.chunk_overlap,
        )
        for idx, piece in enumerate(pieces, start=1):
            t_hash = text_sha256(piece)
            if t_hash in seen_hashes:
                continue
            seen_hashes.add(t_hash)
            raw_loc = dict(doc.locator)
            if "section" not in raw_loc or len(pieces) > 1:
                raw_loc["section"] = idx
            clean_loc, loc_key = normalize_locator(raw_loc)
            candidates.append(
                {
                    "_id": str(uuid4()),
                    "notebook_id": notebook_id,
                    "source_id": source_id,
                    "source_type": doc.source_type,
                    "is_ephemeral": True,
                    "locator": clean_loc,
                    "locator_key": loc_key,
                    "title": doc.title,
                    "url": doc.url,
                    "text": piece,
                    "text_hash": t_hash,
                }
            )

    if not candidates:
        return LiveRankedResult()

    # Step 1: Keyword / BM25 prefilter down to MAX_NEW_CHUNKS (never query Atlas for live chunks)
    bm25_all = bm25_scores(query, [c["text"] for c in candidates])
    for chunk, b_score in zip(candidates, bm25_all):
        chunk["_bm25_score"] = b_score

    candidates.sort(key=lambda c: float(c["_bm25_score"]), reverse=True)
    shortlisted = candidates[: max(1, settings.max_new_chunks)]

    # Step 2: Embed shortlisted live chunks + query locally via FastEmbedder
    active_embedder = embedder or FastEmbedder(settings.embed_model)
    doc_vectors = await asyncio.to_thread(
        active_embedder.embed_documents,
        [c["text"] for c in shortlisted],
    )
    q_bin = await embed_query_vector(query, settings, embedder=active_embedder)
    q_arr = unpack_vector(q_bin)

    for chunk, raw_vec in zip(shortlisted, doc_vectors):
        arr = np.asarray(raw_vec, dtype=np.float32)
        chunk["embedding"] = pack_vector(arr)
        chunk["_cosine_score"] = _cosine_similarity(q_arr, arr)

    bm25_ranked = sorted(shortlisted, key=lambda c: float(c["_bm25_score"]), reverse=True)
    vec_ranked = sorted(shortlisted, key=lambda c: float(c["_cosine_score"]), reverse=True)
    return LiveRankedResult(
        vector_ranked=vec_ranked,
        bm25_ranked=bm25_ranked,
        persist_chunks=shortlisted,
    )


async def persist_ephemeral_chunks(
    *,
    db: Any,
    chunks: list[dict[str, Any]],
    ttl_days: int,
) -> int:
    """Persist ephemeral live chunks idempotently with expires_at TTL in background."""
    if db is None or not chunks:
        return 0

    now = utc_now()
    expires_at = now + timedelta(days=max(1, ttl_days))
    cols = db["chunks"]
    ops: list[UpdateOne] = []
    for chunk in chunks:
        filt = {
            "source_id": chunk["source_id"],
            "locator_key": chunk["locator_key"],
            "text_hash": chunk["text_hash"],
        }
        doc = {
            "_id": chunk.get("_id") or str(uuid4()),
            "notebook_id": chunk["notebook_id"],
            "source_id": chunk["source_id"],
            "source_type": chunk["source_type"],
            "is_ephemeral": True,
            "locator": chunk.get("locator") or {},
            "locator_key": chunk["locator_key"],
            "title": chunk["title"],
            "url": chunk.get("url"),
            "text": chunk["text"],
            "text_hash": chunk["text_hash"],
            "embedding": chunk["embedding"],
            "expires_at": expires_at,
            "created_at": now,
        }
        ops.append(UpdateOne(filt, {"$setOnInsert": doc}, upsert=True))

    if hasattr(cols, "bulk_write"):
        await cols.bulk_write(ops, ordered=False)
    else:
        for op in ops:
            await cols.update_one(op._filter, op._doc, upsert=True)
    return len(ops)
