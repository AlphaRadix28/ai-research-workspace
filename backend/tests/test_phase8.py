"""Phase 8 tests: Mind Map tree validation, 1 auto-retry, page_ranges scoping & cache_key."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Any

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import Settings, ThinkingLevel, load_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.studio import get_studio_llm_router, get_studio_reranker  # noqa: E402
from app.schemas import MindMapNode, MindMapPayload, PageRangeSpec, utc_now  # noqa: E402
from app.services.llm import LLMMessage, LLMRouter  # noqa: E402
from app.services.mindmap import MindMapValidationError, validate_mindmap_tree  # noqa: E402
from app.services.studio_context import (  # noqa: E402
    compute_studio_cache_key,
    locator_in_page_ranges,
    normalize_effective_ranges,
)


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, field: str, direction: int) -> "_FakeCursor":
        self._docs.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        if length is None:
            return [deepcopy(d) for d in self._docs]
        return [deepcopy(d) for d in self._docs[:length]]


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for key, cond in filt.items():
            if key == "$and":
                if not all(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif key == "$or":
                if not any(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif "." in key:
                # Support nested locator.page range queries in fake DB
                cur: Any = doc
                for part in key.split("."):
                    cur = cur.get(part) if isinstance(cur, dict) else None
                if isinstance(cond, dict):
                    if "$gte" in cond and (cur is None or cur < cond["$gte"]):
                        return False
                    if "$lte" in cond and (cur is None or cur > cond["$lte"]):
                        return False
                elif cur != cond:
                    return False
            elif isinstance(cond, dict):
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
            elif doc.get(key) != cond:
                return False
        return True

    def find(
        self, filt: dict[str, Any], projection: dict[str, int] | None = None
    ) -> _FakeCursor:
        matched = [d for d in self.docs if self._matches(d, filt)]
        if projection:
            matched = [
                {k: v for k, v in d.items() if projection.get(k) or k == "_id"}
                for d in matched
            ]
        return _FakeCursor(matched)

    async def find_one(self, filt: dict[str, Any]) -> dict[str, Any] | None:
        for d in self.docs:
            if self._matches(d, filt):
                return deepcopy(d)
        return None

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(deepcopy(doc))

    async def update_one(
        self, filt: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> None:
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, inc in update["$inc"].items():
                        d[k] = int(d.get(k, 0)) + int(inc)
                return
        if upsert:
            doc = deepcopy(filt)
            if "$setOnInsert" in update:
                doc.update(deepcopy(update["$setOnInsert"]))
            if "$set" in update:
                doc.update(deepcopy(update["$set"]))
            if "$inc" in update:
                for k, inc in update["$inc"].items():
                    doc[k] = int(doc.get(k, 0)) + int(inc)
            self.docs.append(doc)


class _FakeDB:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {
            "notebooks": _FakeCollection(),
            "sources": _FakeCollection(),
            "chunks": _FakeCollection(),
            "artifacts": _FakeCollection(),
            "usage": _FakeCollection(),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols[name]


class _IdentityReranker:
    def rerank(self, query: str, documents: list[str]) -> list[float]:
        _ = query
        return [float(len(documents) - i) for i in range(len(documents))]


class _ScriptedStudioProvider:
    def __init__(self, outcomes: list[str] | None = None) -> None:
        self.outcomes = outcomes or []
        self.calls: list[dict[str, Any]] = []

    def is_configured(self, settings: Settings) -> bool:
        _ = settings
        return True

    async def generate_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        response_model: Any = None,
        temperature: float | None = None,
    ) -> str:
        _ = (settings, response_model, temperature)
        self.calls.append({"model": model, "thinking_level": thinking_level, "messages": messages})
        return self.outcomes.pop(0)

    async def stream_text(self, **kwargs: Any):  # pragma: no cover
        _ = kwargs
        if False:
            yield ""


def test_mindmap_tree_validation_constraints() -> None:
    """Validates 1 root, <=60 nodes, depth <=4, connectivity, and valid citations."""
    valid = MindMapPayload(
        nodes=[
            MindMapNode(id="r", parent_id=None, label="Root", summary="Top", citations=["S1", "S99"]),
            MindMapNode(id="c1", parent_id="r", label="L2", summary="Sub", citations=["S2"]),
            MindMapNode(id="g1", parent_id="c1", label="L3", summary="Leaf", citations=[]),
            MindMapNode(id="gg1", parent_id="g1", label="L4", summary="Deepest", citations=[]),
        ]
    )
    cleaned = validate_mindmap_tree(valid, {"S1", "S2"})
    assert cleaned.nodes[0].citations == ["S1"]

    # Rejects 2 roots
    with pytest.raises(MindMapValidationError, match="exactly 1 root"):
        validate_mindmap_tree(
            MindMapPayload(
                nodes=[
                    MindMapNode(id="r1", parent_id=None, label="A", summary="a"),
                    MindMapNode(id="r2", parent_id=None, label="B", summary="b"),
                ]
            ),
            set(),
        )

    # Rejects depth 5 (> 4)
    with pytest.raises(MindMapValidationError, match="exceeding max depth 4"):
        validate_mindmap_tree(
            MindMapPayload(
                nodes=[
                    MindMapNode(id="1", parent_id=None, label="L1", summary="s"),
                    MindMapNode(id="2", parent_id="1", label="L2", summary="s"),
                    MindMapNode(id="3", parent_id="2", label="L3", summary="s"),
                    MindMapNode(id="4", parent_id="3", label="L4", summary="s"),
                    MindMapNode(id="5", parent_id="4", label="L5", summary="s"),
                ]
            ),
            set(),
        )

    # Rejects cycles / unreachable nodes
    with pytest.raises(MindMapValidationError, match="Disconnected"):
        validate_mindmap_tree(
            MindMapPayload(
                nodes=[
                    MindMapNode(id="r", parent_id=None, label="Root", summary="s"),
                    MindMapNode(id="a", parent_id="b", label="A", summary="s"),
                    MindMapNode(id="b", parent_id="a", label="B", summary="s"),
                ]
            ),
            set(),
        )


def test_mindmap_auto_retry_excludes_groq_and_handles_retry_failure() -> None:
    """Studio excludes Groq, auto-retries invalid tree once, and returns 502 if retry also fails."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "APP_TOKEN": "tok",
            "GEMINI_API_KEY": "g-key",
            "GROQ_API_KEY": "q-key",
            "CHAIN_STUDIO": "groq:openai/gpt-oss-120b,gemini:gemini-4-hydrogen",
            "THINKING_LEVEL_STUDIO": "low",
        },
    )
    db = _FakeDB()
    groq_p = _ScriptedStudioProvider([])
    bad_two_roots = json.dumps(
        {
            "nodes": [
                {"id": "r1", "parent_id": None, "label": "Root 1", "summary": "S", "citations": ["S1"]},
                {"id": "r2", "parent_id": None, "label": "Root 2", "summary": "S", "citations": []},
            ]
        }
    )
    fixed_tree = json.dumps(
        {
            "nodes": [
                {"id": "r1", "parent_id": None, "label": "Main", "summary": "Overview", "citations": ["S1"]},
                {"id": "c1", "parent_id": "r1", "label": "Branch", "summary": "Details", "citations": ["S99"]},
            ]
        }
    )
    gemini_p = _ScriptedStudioProvider(
        [
            bad_two_roots,
            fixed_tree,
            bad_two_roots,
            bad_two_roots,
        ]
    )

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Studio NB", "created_at": utc_now()}
        )
        await db["sources"].insert_one(
            {
                "_id": "src-1",
                "notebook_id": "nb-1",
                "type": "pdf",
                "title": "Architecture.pdf",
                "status": "ready",
                "content_hash": "hash-v1",
                "summary": "Covers layered attention architectures.",
                "key_topics": ["Attention"],
            }
        )
        await db["chunks"].insert_one(
            {
                "_id": "ch-1",
                "notebook_id": "nb-1",
                "source_id": "src-1",
                "source_type": "pdf",
                "is_ephemeral": False,
                "locator": {"page": 1},
                "title": "Architecture.pdf",
                "text": "Attention connects layers cleanly.",
                "text_hash": "th-1",
            }
        )

        app = create_app(settings)
        router = LLMRouter(
            settings=settings,
            db=db,
            providers={"groq": groq_p, "gemini": gemini_p},
            backoff_sec=0.0,
        )
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_studio_llm_router] = lambda: router
        app.dependency_overrides[get_studio_reranker] = lambda: _IdentityReranker()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) First call fails tree validation once -> auto-retries on Gemini (never Groq!) -> succeeds
            r1 = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={"source_ids": ["src-1"], "instruction": "Focus on basics"},
            )
            assert r1.status_code == 200
            art = r1.json()
            assert len(groq_p.calls) == 0
            assert len(gemini_p.calls) == 2
            assert gemini_p.calls[0]["thinking_level"] == "low"
            assert art["data"]["nodes"][0]["label"] == "Main"
            assert art["data"]["nodes"][1]["citations"] == []  # stripped S99

            # 2) Different instruction misses cache and fails both initial + retry -> returns 502 without saving
            r2 = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={"source_ids": ["src-1"], "instruction": "Always broken"},
            )
            assert r2.status_code == 502
            assert len(db["artifacts"].docs) == 1

    asyncio.run(_run())


def test_studio_page_ranges_filtering_non_paginated_ignore_and_cache_hits() -> None:
    """page_ranges filters numeric locators, ignores repo/audio/youtube, and varies cache_key."""
    assert locator_in_page_ranges(
        "pdf", {"page": 3}, [PageRangeSpec(source_id="s1", from_unit=2, to_unit=4)]
    ) is True
    assert locator_in_page_ranges(
        "pdf", {"page": 5}, [PageRangeSpec(source_id="s1", from_unit=2, to_unit=4)]
    ) is False
    assert locator_in_page_ranges(
        "audio", {"t_start": 18.5}, [PageRangeSpec(source_id="s2", from_unit=1, to_unit=2)]
    ) is True

    eff = normalize_effective_ranges(
        [
            PageRangeSpec(source_id="s-audio", from_unit=1, to_unit=2),
            PageRangeSpec(source_id="s-pdf", from_unit=2, to_unit=3),
        ],
        {"s-audio": {"_id": "s-audio", "type": "audio"}, "s-pdf": {"_id": "s-pdf", "type": "pdf"}},
    )
    assert eff == [{"source_id": "s-pdf", "from": 2, "to": 3}]

    k_a = compute_studio_cache_key(
        studio_type="mindmap",
        active_sources=[{"_id": "s1", "content_hash": "h1"}],
        effective_ranges=[{"source_id": "s1", "from": 2, "to": 3}],
        instruction="Overview",
        report_kind=None,
    )
    k_b = compute_studio_cache_key(
        studio_type="mindmap",
        active_sources=[{"_id": "s1", "content_hash": "h1"}],
        effective_ranges=[{"source_id": "s1", "from": 4, "to": 5}],
        instruction="Overview",
        report_kind=None,
    )
    assert k_a != k_b

    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"APP_TOKEN": "tok", "GEMINI_API_KEY": "g-key", "CHAIN_STUDIO": "gemini:gemini-4-hydrogen"},
    )
    db = _FakeDB()
    valid_map_a = json.dumps(
        {"nodes": [{"id": "root", "parent_id": None, "label": "Pages 2-3 + Audio", "summary": "Scoped.", "citations": ["S1"]}]}
    )
    valid_map_b = json.dumps(
        {"nodes": [{"id": "root", "parent_id": None, "label": "Page 5 + Audio", "summary": "Other range.", "citations": ["S1"]}]}
    )
    provider = _ScriptedStudioProvider([valid_map_a, valid_map_b])

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Range NB", "created_at": utc_now()}
        )
        await db["sources"].insert_one(
            {"_id": "s-pdf", "notebook_id": "nb-1", "type": "pdf", "title": "Book.pdf", "status": "ready", "content_hash": "h-pdf"}
        )
        await db["sources"].insert_one(
            {"_id": "s-audio", "notebook_id": "nb-1", "type": "audio", "title": "Talk.mp3", "status": "ready", "content_hash": "h-aud"}
        )
        await db["chunks"].insert_one(
            {"_id": "c1", "notebook_id": "nb-1", "source_id": "s-pdf", "source_type": "pdf", "is_ephemeral": False, "locator": {"page": 1}, "title": "Book.pdf", "text": "Page one intro", "text_hash": "p1"}
        )
        await db["chunks"].insert_one(
            {"_id": "c2", "notebook_id": "nb-1", "source_id": "s-pdf", "source_type": "pdf", "is_ephemeral": False, "locator": {"page": 2}, "title": "Book.pdf", "text": "Page two target", "text_hash": "p2"}
        )
        await db["chunks"].insert_one(
            {"_id": "c3", "notebook_id": "nb-1", "source_id": "s-pdf", "source_type": "pdf", "is_ephemeral": False, "locator": {"page": 5}, "title": "Book.pdf", "text": "Page five conclusion", "text_hash": "p5"}
        )
        await db["chunks"].insert_one(
            {"_id": "ca", "notebook_id": "nb-1", "source_id": "s-audio", "source_type": "audio", "is_ephemeral": False, "locator": {"t_start": 42.0}, "title": "Talk.mp3", "text": "Audio transcript snippet", "text_hash": "pa"}
        )

        app = create_app(settings)
        router = LLMRouter(settings=settings, db=db, providers={"gemini": provider}, backoff_sec=0.0)
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_studio_llm_router] = lambda: router
        app.dependency_overrides[get_studio_reranker] = lambda: _IdentityReranker()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) Page range 2..3 on PDF + ignored range on audio
            r1 = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={
                    "source_ids": ["s-pdf", "s-audio"],
                    "page_ranges": [
                        {"source_id": "s-pdf", "from": 2, "to": 3},
                        {"source_id": "s-audio", "from": 1, "to": 1},
                    ],
                },
            )
            assert r1.status_code == 200
            d1 = r1.json()
            cit_texts_1 = [c["text"] for c in d1["citations"]]
            assert "Page two target" in cit_texts_1
            assert "Audio transcript snippet" in cit_texts_1
            assert "Page one intro" not in cit_texts_1
            assert "Page five conclusion" not in cit_texts_1
            assert len(provider.calls) == 1

            # 2) Same request with only audio range changed -> same effective cache_key -> cache HIT (0 LLM calls)
            r1_cached = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={
                    "source_ids": ["s-pdf", "s-audio"],
                    "page_ranges": [
                        {"source_id": "s-pdf", "from": 2, "to": 3},
                        {"source_id": "s-audio", "from": 9, "to": 10},
                    ],
                },
            )
            assert r1_cached.status_code == 200
            assert r1_cached.json()["id"] == d1["id"]
            assert len(provider.calls) == 1

            # 3) Different PDF page range 5..5 -> cache MISS -> generates new artifact
            r2 = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={
                    "source_ids": ["s-pdf", "s-audio"],
                    "page_ranges": [{"source_id": "s-pdf", "from": 5, "to": 5}],
                },
            )
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["id"] != d1["id"]
            assert len(provider.calls) == 2
            cit_texts_2 = [c["text"] for c in d2["citations"]]
            assert "Page five conclusion" in cit_texts_2
            assert "Page two target" not in cit_texts_2

            # 4) GET /artifacts returns both saved mind maps
            arts = await client.get("/notebooks/nb-1/artifacts?type=mindmap")
            assert arts.status_code == 200
            assert len(arts.json()["artifacts"]) == 2

    asyncio.run(_run())


def test_studio_validation_ready_sources_and_unsupported_types() -> None:
    """Requires ready sources in the target notebook and guards unimplemented Phase 11+ types."""
    settings = load_settings(env_file=Path("/nonexistent/.env"), environ={"APP_TOKEN": "tok"})
    db = _FakeDB()

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Empty NB", "created_at": utc_now()}
        )
        await db["sources"].insert_one(
            {"_id": "src-queued", "notebook_id": "nb-1", "type": "pdf", "title": "Q.pdf", "status": "queued"}
        )

        app = create_app(settings)
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_no_ready = await client.post(
                "/notebooks/nb-1/studio/mindmap",
                json={"source_ids": ["src-queued"]},
            )
            assert r_no_ready.status_code == 400
            assert r_no_ready.json()["code"] == "bad_input"

            r_future = await client.post(
                "/notebooks/nb-1/studio/report",
                json={"source_ids": [], "report_kind": "briefing"},
            )
            assert r_future.status_code == 400

    asyncio.run(_run())
