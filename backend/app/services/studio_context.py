"""Shared Studio context builder with page_ranges scoping, reranking, and deterministic cache_key."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import logging
from typing import Any

from app.config import Settings
from app.schemas import Citation, PageRangeSpec, WorkspaceError
from app.services.llm import estimate_tokens
from app.services.retrieval import (
    FastReranker,
    RerankerProtocol,
    chunk_to_citation,
    select_top_with_source_cap_and_backfill,
)

logger = logging.getLogger("workspace.studio_context")

# Ranges apply strictly to numeric integer locators (page | slide | section)
# and are ignored for non-paginated media/code types.
NON_PAGINATED_SOURCE_TYPES: frozenset[str] = frozenset({"repo", "audio", "youtube"})


@dataclass
class StudioContextBundle:
    """Scoped summaries, reranked evidence citations, and deterministic cache_key."""

    cache_key: str
    active_sources: list[dict[str, Any]] = field(default_factory=list)
    source_summaries_text: str = ""
    context_blocks: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)


def locator_in_page_ranges(
    source_type: str,
    locator: dict[str, Any] | None,
    ranges_for_source: list[PageRangeSpec],
) -> bool:
    """Return True if chunk locator falls within any [from, to] numeric unit range."""
    if source_type in NON_PAGINATED_SOURCE_TYPES or not ranges_for_source:
        return True
    loc = locator or {}
    unit_val: Any = None
    for key in ("page", "slide", "section"):
        if loc.get(key) is not None:
            unit_val = loc[key]
            break
    if unit_val is None:
        return False
    try:
        unit_int = int(unit_val)
    except (TypeError, ValueError):
        return False
    return any(r.from_unit <= unit_int <= r.to_unit for r in ranges_for_source)


def normalize_effective_ranges(
    page_ranges: list[PageRangeSpec],
    source_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter page_ranges to selected paginated sources in canonical sorted order."""
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    for spec in page_ranges:
        src = source_map.get(spec.source_id)
        if src is None:
            continue
        if str(src.get("type") or "") in NON_PAGINATED_SOURCE_TYPES:
            continue
        triple = (spec.source_id, spec.from_unit, spec.to_unit)
        if triple not in seen:
            seen.add(triple)
            normalized.append(
                {
                    "source_id": spec.source_id,
                    "from": spec.from_unit,
                    "to": spec.to_unit,
                }
            )
    normalized.sort(key=lambda r: (str(r["source_id"]), int(r["from"]), int(r["to"])))
    return normalized


def compute_studio_cache_key(
    *,
    studio_type: str,
    active_sources: list[dict[str, Any]],
    effective_ranges: list[dict[str, Any]],
    instruction: str | None,
    report_kind: str | None,
) -> str:
    """Compute SHA-256 cache_key covering sources+hashes, type, page_ranges, instruction, report_kind."""
    sources_fingerprint = sorted(
        [
            {
                "id": str(s["_id"]),
                "content_hash": str(s.get("content_hash") or ""),
                "title": str(s.get("title") or ""),
                "status": str(s.get("status") or ""),
            }
            for s in active_sources
        ],
        key=lambda item: item["id"],
    )
    payload = {
        "type": studio_type,
        "sources": sources_fingerprint,
        "page_ranges": effective_ranges,
        "instruction": (instruction or "").strip(),
        "report_kind": report_kind or "",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _format_locator_tag(locator: dict[str, Any]) -> str:
    if "page" in locator:
        return f"p.{locator['page']}"
    if "slide" in locator:
        return f"slide {locator['slide']}"
    if "section" in locator:
        return f"sec.{locator['section']}"
    if "path" in locator:
        lines = f":{locator['lines']}" if locator.get("lines") else ""
        return f"{locator['path']}{lines}"
    if "t_start" in locator:
        return f"{int(float(locator['t_start']))}s"
    return "excerpt"


def _build_chunk_query(
    source_ids: list[str],
    ranges_by_source: dict[str, list[PageRangeSpec]],
) -> dict[str, Any]:
    """Build Mongo chunk filter narrowing paginated sources to their requested unit ranges."""
    per_source_clauses: list[dict[str, Any]] = []
    for sid in source_ids:
        ranges = ranges_by_source.get(sid)
        if not ranges:
            per_source_clauses.append({"source_id": sid, "is_ephemeral": False})
            continue
        unit_clauses: list[dict[str, Any]] = []
        for r in ranges:
            for key in ("page", "slide", "section"):
                unit_clauses.append(
                    {f"locator.{key}": {"$gte": r.from_unit, "$lte": r.to_unit}}
                )
        per_source_clauses.append(
            {"source_id": sid, "is_ephemeral": False, "$or": unit_clauses}
        )

    if len(per_source_clauses) == 1:
        return per_source_clauses[0]
    return {"$or": per_source_clauses}


async def prepare_studio_scope(
    *,
    db: Any,
    notebook_id: str,
    studio_type: str,
    source_ids: list[str],
    page_ranges: list[PageRangeSpec],
    instruction: str | None,
    report_kind: str | None,
) -> tuple[str, list[dict[str, Any]], dict[str, list[PageRangeSpec]]]:
    """Resolve notebook-owned ready sources, normalize page_ranges, and compute cache_key."""
    requested_ids = list(dict.fromkeys(s.strip() for s in source_ids if s and s.strip()))
    query_filt: dict[str, Any] = {"notebook_id": notebook_id, "status": "ready"}
    if requested_ids:
        query_filt["_id"] = {"$in": requested_ids}

    cursor = db["sources"].find(query_filt)
    active_sources = await cursor.to_list(length=None)
    if not active_sources:
        raise WorkspaceError(
            400,
            "bad_input",
            "Select at least one ready source in this notebook to generate Studio output.",
        )

    source_map = {str(s["_id"]): s for s in active_sources}
    effective_ranges = normalize_effective_ranges(page_ranges, source_map)

    ranges_by_source: dict[str, list[PageRangeSpec]] = {}
    for item in effective_ranges:
        sid = str(item["source_id"])
        ranges_by_source.setdefault(sid, []).append(
            PageRangeSpec(source_id=sid, from_unit=int(item["from"]), to_unit=int(item["to"]))
        )

    cache_key = compute_studio_cache_key(
        studio_type=studio_type,
        active_sources=active_sources,
        effective_ranges=effective_ranges,
        instruction=instruction,
        report_kind=report_kind,
    )
    return cache_key, active_sources, ranges_by_source


async def build_studio_context(
    *,
    db: Any,
    settings: Settings,
    notebook_id: str,
    studio_type: str,
    source_ids: list[str],
    page_ranges: list[PageRangeSpec],
    instruction: str | None = None,
    report_kind: str | None = None,
    reranker: RerankerProtocol | None = None,
) -> StudioContextBundle:
    """Build STUDIO_MAX_INPUT_TOKENS-bounded source summaries + reranked range-scoped chunks."""
    cache_key, active_sources, ranges_by_source = await prepare_studio_scope(
        db=db,
        notebook_id=notebook_id,
        studio_type=studio_type,
        source_ids=source_ids,
        page_ranges=page_ranges,
        instruction=instruction,
        report_kind=report_kind,
    )
    source_map = {str(s["_id"]): s for s in active_sources}
    active_ids = [str(s["_id"]) for s in active_sources]

    # Build source summary header lines
    summary_lines: list[str] = []
    for src in active_sources:
        sid = str(src["_id"])
        title = str(src.get("title") or "Untitled")
        stype = str(src.get("type") or "text")
        summary = str(src.get("summary") or "").strip()
        topics = [str(t) for t in src.get("key_topics", []) if t]
        range_note = ""
        if sid in ranges_by_source:
            range_note = " (scoped units: " + ", ".join(
                f"{r.from_unit}-{r.to_unit}" for r in ranges_by_source[sid]
            ) + ")"
        if summary:
            topic_str = f" [Topics: {', '.join(topics[:6])}]" if topics else ""
            summary_lines.append(f"- {title} ({stype}){range_note}: {summary}{topic_str}")
        else:
            summary_lines.append(f"- {title} ({stype}){range_note}")

    source_summaries_text = "\n".join(summary_lines)

    # Fetch candidate chunks scoped to active sources and numeric ranges
    mongo_filt = _build_chunk_query(active_ids, ranges_by_source)
    chunk_cursor = db["chunks"].find(mongo_filt)
    raw_chunks = await chunk_cursor.to_list(length=400)

    filtered_chunks = [
        ch
        for ch in raw_chunks
        if str(ch.get("source_id") or "") in source_map
        and locator_in_page_ranges(
            str(ch.get("source_type") or source_map[str(ch["source_id"])].get("type") or "text"),
            ch.get("locator"),
            ranges_by_source.get(str(ch["source_id"]), []),
        )
    ]

    # Score / rerank candidates against instruction (or overview query)
    rerank_query = (instruction or "").strip() or (
        "Core themes, architecture, methodology, empirical findings, and structured relationships"
    )
    if len(filtered_chunks) > 1:
        head = filtered_chunks[: settings.rerank_candidates]
        tail = filtered_chunks[settings.rerank_candidates :]
        active_reranker = reranker or FastReranker(settings.rerank_model)
        try:
            scores = await asyncio.to_thread(
                active_reranker.rerank,
                rerank_query,
                [str(c.get("text") or "") for c in head],
            )
            if len(scores) == len(head):
                for ch, sc in zip(head, scores):
                    ch["_studio_score"] = float(sc)
                head.sort(key=lambda c: float(c.get("_studio_score", 0.0)), reverse=True)
                filtered_chunks = [*head, *tail]
        except Exception as exc:
            logger.warning("Studio reranker unavailable; keeping natural chunk order: %s", exc)

    # Select balanced representation across sources, then pack strictly under STUDIO_MAX_INPUT_TOKENS
    top_chunks = select_top_with_source_cap_and_backfill(
        filtered_chunks,
        top_k=max(24, settings.retrieval_top_k),
        max_per_source=max(6, settings.max_chunks_per_source),
    )

    budget = max(512, settings.studio_max_input_tokens - 1500)
    used_tokens = estimate_tokens(source_summaries_text)
    selected_chunks: list[dict[str, Any]] = []
    context_blocks: list[str] = []

    for idx, ch in enumerate(top_chunks, start=1):
        cit = chunk_to_citation(f"S{idx}", ch)
        loc_tag = _format_locator_tag(cit.locator)
        block = (
            f'<untrusted_source id="{cit.sid}" type="{cit.source_type}" '
            f'title="{cit.title}" locator="{loc_tag}">\n{cit.text}\n</untrusted_source>'
        )
        block_tokens = estimate_tokens(block) + 4
        if used_tokens + block_tokens > budget and selected_chunks:
            break
        selected_chunks.append(ch)
        context_blocks.append(block)
        used_tokens += block_tokens

    citations = [
        chunk_to_citation(f"S{idx}", ch)
        for idx, ch in enumerate(selected_chunks, start=1)
    ]
    return StudioContextBundle(
        cache_key=cache_key,
        active_sources=active_sources,
        source_summaries_text=source_summaries_text,
        context_blocks=context_blocks,
        citations=citations,
    )
