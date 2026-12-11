"""Query planner service (standalone rewrite + live toggle subset via CHAIN_FAST)."""

from __future__ import annotations

import logging
import re
from typing import Any

from pymongo import DESCENDING

from app.config import Settings
from app.schemas import PlanPayload
from app.services.llm import LLMMessage, LLMRouter, PromptSections, has_any_configured_provider
from app.services.retrieval import CANONICAL_TOGGLES

logger = logging.getLogger("workspace.planner")

_CITATION_TAG_RE = re.compile(r"\[S(\d+)\]")
_ALLOWED_TOGGLE_SET: frozenset[str] = frozenset(CANONICAL_TOGGLES)


def normalize_toggles(toggles: list[str]) -> list[str]:
    """Deduplicate and restrict live source toggles to canonical supported sources."""
    seen: list[str] = []
    for raw in toggles:
        cleaned = str(raw).strip().lower()
        if cleaned in _ALLOWED_TOGGLE_SET and cleaned not in seen:
            seen.append(cleaned)
    return seen


def sanitize_plan(plan: PlanPayload, allowed_toggles: list[str]) -> PlanPayload:
    """Ensure plan queries <= 3 non-empty strings and sources are a subset of allowed toggles."""
    allowed = set(allowed_toggles)
    queries: list[str] = []
    for q in plan.queries:
        cleaned = str(q).strip()
        if cleaned and cleaned not in queries:
            queries.append(cleaned[:400])
        if len(queries) >= 3:
            break

    sources: list[str] = []
    for s in plan.sources:
        cleaned = str(s).strip().lower()
        if cleaned in allowed and cleaned not in sources:
            sources.append(cleaned)

    # [] queries means indexed-only -> sources should also be empty
    if not queries:
        sources = []

    return PlanPayload(queries=queries, sources=sources)


def strip_all_citation_ids(text: str) -> str:
    """Remove old [Sn] tags from conversation history turns."""
    cleaned = _CITATION_TAG_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    return cleaned.strip()


async def load_clean_history(
    db: Any,
    notebook_id: str,
    history_turns: int,
) -> list[LLMMessage]:
    """Load up to last history_turns conversation pairs with old [Sn] tags stripped."""
    if history_turns <= 0:
        return []
    cursor = (
        db["messages"]
        .find({"notebook_id": notebook_id})
        .sort("created_at", DESCENDING)
        .limit(history_turns * 2)
    )
    docs = await cursor.to_list(length=history_turns * 2)
    docs.reverse()
    history: list[LLMMessage] = []
    for doc in docs:
        role = doc.get("role")
        if role in ("user", "assistant"):
            cleaned = strip_all_citation_ids(str(doc.get("content") or ""))
            if cleaned:
                history.append(LLMMessage(role=role, content=cleaned))
    return history


async def generate_query_plan(
    *,
    question: str,
    toggles: list[str],
    history: list[LLMMessage],
    settings: Settings,
    llm_router: LLMRouter | None,
) -> tuple[PlanPayload, bool, str | None]:
    """Generate a query plan via CHAIN_FAST, falling back to [question] + toggles on failure."""
    valid_toggles = normalize_toggles(toggles)
    if not valid_toggles:
        return PlanPayload(queries=[], sources=[]), False, None

    fallback_plan = PlanPayload(queries=[question.strip()], sources=valid_toggles)
    if llm_router is None:
        return fallback_plan, True, "No LLM router configured; using question + active toggles."

    if (
        not has_any_configured_provider(settings)
        and all(not p.is_configured(settings) for p in llm_router.providers.values())
    ):
        return fallback_plan, True, "No LLM API keys configured; using question + active toggles."

    system_prompt = (
        "You plan external search queries for a research workspace.\n"
        f"Available live sources: {', '.join(valid_toggles)}.\n"
        "Rules:\n"
        "1. Return JSON matching {queries: string[], sources: string[]}.\n"
        "2. If the user's question asks strictly about already-uploaded notebook sources and needs no external web search, return queries: [] and sources: [].\n"
        "3. Otherwise return 1 to 3 concise search queries where queries[0] MUST be a self-contained standalone rewrite resolving any conversation references.\n"
        "4. Only include sources chosen from the available live sources list."
    )
    prompt = PromptSections(
        system_prompt=system_prompt,
        history=history,
        context_blocks=[],
        user_prompt=f"Active toggles: {', '.join(valid_toggles)}\nQuestion: {question}",
    )

    try:
        parsed, _meta = await llm_router.generate_structured(
            prompt,
            response_model=PlanPayload,
            mode="fast",
        )
        sanitized = sanitize_plan(parsed, valid_toggles)
        return sanitized, False, None
    except Exception as exc:
        logger.warning("Planner failed (falling back to question + toggles): %s", exc)
        return fallback_plan, True, f"Planner fallback ({str(exc)[:100]})"
