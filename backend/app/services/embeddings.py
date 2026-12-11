"""Local fastembed embedding service with 30-day MongoDB cache and float32 BinData packing."""

from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
import hashlib
import threading
from typing import Any, Protocol, Sequence

from bson.binary import Binary, BinaryVectorDtype
import numpy as np

from app.config import Settings
from app.schemas import utc_now

_EMBED_LOCK = threading.Lock()
_EMBED_INSTANCES: dict[str, Any] = {}


class EmbedderProtocol(Protocol):
    """Protocol for embedding backends (enables deterministic unit tests)."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def pack_vector(vector: Sequence[float] | np.ndarray) -> Binary:
    """Pack float sequence into BSON Binary Subtype 9 (FLOAT32) for Atlas Vector Search."""
    floats = [float(x) for x in vector]
    return Binary.from_vector(floats, dtype=BinaryVectorDtype.FLOAT32)


def unpack_vector(value: Any) -> np.ndarray:
    """Decode BSON Binary vector or list back to 1D float32 numpy array."""
    if isinstance(value, Binary):
        vec = value.as_vector(return_numpy=True)
        return np.asarray(vec.data if hasattr(vec, "data") else vec, dtype=np.float32)
    return np.asarray(value, dtype=np.float32)


def _get_fastembed_model(model_name: str) -> Any:
    with _EMBED_LOCK:
        model = _EMBED_INSTANCES.get(model_name)
        if model is None:
            from fastembed import TextEmbedding

            model = TextEmbedding(model_name=model_name)
            _EMBED_INSTANCES[model_name] = model
        return model


class FastEmbedder:
    """Thread-safe local fastembed wrapper (zero external API quota)."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = _get_fastembed_model(self.model_name)
        with _EMBED_LOCK:
            vectors = list(model.passage_embed(texts))
        return [[float(x) for x in vec] for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        model = _get_fastembed_model(self.model_name)
        with _EMBED_LOCK:
            vectors = list(model.query_embed(text))
        return [float(x) for x in vectors[0]]


def text_sha256(text: str) -> str:
    """Return canonical SHA-256 hex digest for text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def embed_query_vector(
    query: str,
    settings: Settings,
    embedder: EmbedderProtocol | None = None,
) -> Binary:
    """Embed a single retrieval query into a float32 BinData vector."""
    active_embedder = embedder or FastEmbedder(settings.embed_model)
    vec = await asyncio.to_thread(active_embedder.embed_query, query)
    return pack_vector(vec)


async def embed_texts_with_cache(
    texts: list[str],
    db: Any,
    settings: Settings,
    embedder: EmbedderProtocol | None = None,
) -> list[Binary]:
    """Return BinData float32 vectors for texts, caching by (text_hash, model)."""
    if not texts:
        return []

    active_embedder = embedder or FastEmbedder(settings.embed_model)
    hashes = [text_sha256(t) for t in texts]
    unique_hashes = list(dict.fromkeys(hashes))
    now = utc_now()

    cache_col = db["embedding_cache"]
    cursor = cache_col.find(
        {"text_hash": {"$in": unique_hashes}, "model": settings.embed_model}
    )
    cached_docs = await cursor.to_list(length=None)

    cached_vectors: dict[str, Binary] = {}
    for doc in cached_docs:
        exp = doc.get("expires_at")
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp is None or exp > now:
            raw_vec = doc.get("embedding")
            if raw_vec is not None:
                cached_vectors[str(doc["text_hash"])] = (
                    raw_vec if isinstance(raw_vec, Binary) else pack_vector(raw_vec)
                )

    missing_pairs: list[tuple[str, str]] = []
    seen_missing: set[str] = set()
    for text, h in zip(texts, hashes):
        if h not in cached_vectors and h not in seen_missing:
            seen_missing.add(h)
            missing_pairs.append((h, text))

    if missing_pairs:
        expires_at = now + timedelta(days=settings.embed_cache_ttl_days)
        batch_size = max(1, settings.embed_batch_size)
        for idx in range(0, len(missing_pairs), batch_size):
            batch = missing_pairs[idx : idx + batch_size]
            batch_texts = [t for _, t in batch]
            vectors = await asyncio.to_thread(active_embedder.embed_documents, batch_texts)
            if len(vectors) != len(batch_texts):
                raise RuntimeError(
                    f"Embedder returned {len(vectors)} vectors for {len(batch_texts)} inputs."
                )

            for (h, _), vec in zip(batch, vectors):
                packed = pack_vector(vec)
                cached_vectors[h] = packed
                await cache_col.update_one(
                    {"text_hash": h, "model": settings.embed_model},
                    {
                        "$set": {
                            "text_hash": h,
                            "model": settings.embed_model,
                            "embedding": packed,
                            "expires_at": expires_at,
                        }
                    },
                    upsert=True,
                )

    return [cached_vectors[h] for h in hashes]
