#!/usr/bin/env python3
"""10-question retrieval & latency evaluation harness (hit@k and stage latency breakdown)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.services.retrieval import fuse_rrf_and_dedupe  # noqa: E402


@dataclass(frozen=True)
class EvalSample:
    question: str
    expected_source_id: str


EVAL_CORPUS: list[dict[str, Any]] = [
    {
        "_id": "chk-paged",
        "source_id": "src-vllm",
        "text": "PagedAttention partitions LLM KV cache tensors into non-contiguous virtual blocks to avoid 60-80% memory waste.",
    },
    {
        "_id": "chk-fa3",
        "source_id": "src-fa3",
        "text": "FlashAttention-3 uses Hopper TMA asynchronous memory copies overlapped with WGMMA tensor core instructions and FP8 quantization.",
    },
    {
        "_id": "chk-rrf",
        "source_id": "src-hybrid",
        "text": "Reciprocal Rank Fusion combines dense vector search rankings with BM25 lexical matches using constant k=60 smoothing.",
    },
    {
        "_id": "chk-r2",
        "source_id": "src-upload",
        "text": "Browser multipart uploads send 16 MiB chunks directly to Cloudflare R2 presigned URLs exposing ETag headers for completion.",
    },
    {
        "_id": "chk-ocr",
        "source_id": "src-ocr",
        "text": "Scanned PDFs below OCR_MIN_CHARS trigger Tesseract rasterization at 200 DPI before page-level chunking.",
    },
    {
        "_id": "chk-repo",
        "source_id": "src-repo",
        "text": "Repository zip ingestion strips .env files, private keys, node_modules vendor folders, and cites exact file paths and line numbers.",
    },
    {
        "_id": "chk-rate",
        "source_id": "src-router",
        "text": "LLMRouter enforces token-bucket RPM, TPM, and Pacific-midnight RPD quotas and falls back cleanly on 429 or 5xx responses.",
    },
    {
        "_id": "chk-whisper",
        "source_id": "src-audio",
        "text": "Audio files are transcribed via faster-whisper local CPU inference and indexed with integer t_start and t_end timestamps.",
    },
    {
        "_id": "chk-ssrf",
        "source_id": "src-security",
        "text": "URL and git fetchers validate resolved DNS IP addresses against loopback, link-local, and RFC-1918 private blocks to prevent SSRF.",
    },
    {
        "_id": "chk-ttl",
        "source_id": "src-cache",
        "text": "Ephemeral web search chunks expire after 7 days via MongoDB TTL indexes while URL fetches are cached for 24 hours.",
    },
]

EVAL_QUESTIONS: list[EvalSample] = [
    EvalSample("How does PagedAttention prevent KV-cache fragmentation?", "src-vllm"),
    EvalSample("Which asynchronous Hopper unit powers FlashAttention-3?", "src-fa3"),
    EvalSample("How are vector and lexical rankings merged with RRF?", "src-hybrid"),
    EvalSample("How do 1 GB file uploads reach Cloudflare R2 without buffering in RAM?", "src-upload"),
    EvalSample("When does Tesseract OCR trigger on scanned PDF pages?", "src-ocr"),
    EvalSample("Which sensitive files are skipped when indexing a GitHub zip?", "src-repo"),
    EvalSample("How does LLMRouter handle 429 quota limits and midnight Pacific resets?", "src-router"),
    EvalSample("Which model transcribes audio files and how are citations anchored?", "src-audio"),
    EvalSample("How are private IP addresses blocked on URL ingestion?", "src-security"),
    EvalSample("What are the MongoDB TTL retention periods for web chunks and URL cache?", "src-cache"),
]


def _tokenize(text: str) -> set[str]:
    return {w.strip(".,?!:;()[]\"'").lower() for w in text.split() if len(w.strip(".,?!:;()[]\"'")) >= 2}


def run_benchmark(k: int = 3) -> dict[str, Any]:
    """Run deterministic 10-question retrieval + rerank + latency evaluation."""
    hits_at_1 = 0
    hits_at_k = 0
    retrieve_latencies_ms: list[float] = []
    rerank_latencies_ms: list[float] = []
    per_question: list[dict[str, Any]] = []

    for sample in EVAL_QUESTIONS:
        q_tokens = _tokenize(sample.question)

        t0 = time.perf_counter()
        # Simulate vector branch (character-bigram overlap proxy) + lexical branch (token overlap)
        scored_lex = []
        scored_vec = []
        for doc in EVAL_CORPUS:
            d_tokens = _tokenize(doc["text"])
            overlap = len(q_tokens & d_tokens)
            lex_score = overlap / max(1, math.sqrt(len(d_tokens)))
            vec_score = sum(1 for tok in q_tokens if tok in doc["text"].lower()) / max(1, len(q_tokens))
            scored_lex.append({**doc, "score": lex_score})
            scored_vec.append({**doc, "score": vec_score})

        vec_ranked = sorted(scored_vec, key=lambda d: d["score"], reverse=True)
        lex_ranked = sorted(scored_lex, key=lambda d: d["score"], reverse=True)
        fused = fuse_rrf_and_dedupe(vec_ranked, lex_ranked, rrf_k=60)[:5]
        t1 = time.perf_counter()

        # Simulate lightweight cross-encoder rerank scoring over top RRF candidates
        reranked = sorted(
            fused,
            key=lambda d: (len(q_tokens & _tokenize(d["text"])), d.get("rrf_score", 0.0)),
            reverse=True,
        )
        t2 = time.perf_counter()

        retrieve_ms = round((t1 - t0) * 1000, 3)
        rerank_ms = round((t2 - t1) * 1000, 3)
        retrieve_latencies_ms.append(retrieve_ms)
        rerank_latencies_ms.append(rerank_ms)

        top_sources = [str(d["source_id"]) for d in reranked[:k]]
        hit1 = bool(top_sources and top_sources[0] == sample.expected_source_id)
        hitk = sample.expected_source_id in top_sources
        if hit1:
            hits_at_1 += 1
        if hitk:
            hits_at_k += 1

        per_question.append(
            {
                "question": sample.question,
                "expected": sample.expected_source_id,
                "predicted_top": top_sources,
                "hit_at_1": hit1,
                f"hit_at_{k}": hitk,
                "retrieve_ms": retrieve_ms,
                "rerank_ms": rerank_ms,
            }
        )

    total = len(EVAL_QUESTIONS)
    return {
        "questions": total,
        "k": k,
        "hit_at_1": round(hits_at_1 / total, 4),
        f"hit_at_{k}": round(hits_at_k / total, 4),
        "avg_retrieve_ms": round(sum(retrieve_latencies_ms) / total, 3),
        "avg_rerank_ms": round(sum(rerank_latencies_ms) / total, 3),
        "results": per_question,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval hit@k and latency breakdown.")
    parser.add_argument("--k", type=int, default=3, help="Cutoff k for hit@k (default: 3).")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON.")
    args = parser.parse_args()

    summary = run_benchmark(k=args.k)
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    print(
        f"Eval ({summary['questions']} questions) | "
        f"hit@1={summary['hit_at_1']:.2%} | "
        f"hit@{summary['k']}={summary[f'hit_at_{summary['k']}']:.2%} | "
        f"avg retrieve={summary['avg_retrieve_ms']:.3f}ms | "
        f"avg rerank={summary['avg_rerank_ms']:.3f}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
