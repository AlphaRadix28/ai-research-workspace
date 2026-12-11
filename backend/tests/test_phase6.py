"""Phase 6 tests: hybrid retrieval, RRF, cross-encoder rerank, SSE citations & disconnect abort."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Any, AsyncIterator

import httpx
import numpy as np
from pymongo.errors import OperationFailure
import pytest
from sse_starlette.sse import AppStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import Settings, ThinkingLevel, load_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.research import (  # noqa: E402
    get_llm_router,
    get_query_embedder,
    get_query_reranker,
    sanitize_response_citations,
    strip_all_citation_ids,
)
from app.schemas import utc_now  # noqa: E402
from app.services.llm import LLMMessage, LLMRouter, ProviderCallError  # noqa: E402
from app.services.retrieval import (  # noqa: E402
    build_text_search_pipeline,
    build_vector_search_pipeline,
    fuse_rrf_and_dedupe,
    retrieve_hybrid_chunks,
    select_top_with_source_cap_and_backfill,
)


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, field: str, direction: int) -> "_FakeCursor":
        self._docs.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        return self

    def limit(self, count: int) -> "_FakeCursor":
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        if length is None:
            return [deepcopy(d) for d in self._docs]
        return [deepcopy(d) for d in self._docs[:length]]


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []
        self.aggregate_pipelines: list[list[dict[str, Any]]] = []
        self.fail_text_search = False

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for key, cond in filt.items():
            if key == "$and":
                if not all(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif key == "$or":
                if not any(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif isinstance(cond, dict):
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
                if "$eq" in cond and doc.get(key) != cond["$eq"]:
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
        _ = upsert
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
                return

    @staticmethod
    def _matches_search_compound(doc: dict[str, Any], compound: dict[str, Any]) -> bool:
        for clause in compound.get("filter", []):
            if "equals" in clause:
                eq = clause["equals"]
                if doc.get(eq["path"]) != eq["value"]:
                    return False
            elif "in" in clause:
                inc = clause["in"]
                if doc.get(inc["path"]) not in inc["value"]:
                    return False
            elif "compound" in clause:
                sub = clause["compound"]
                if "should" in sub:
                    if not any(
                        _FakeCollection._matches_search_compound(
                            doc,
                            {"filter": [s]} if "compound" not in s else s["compound"],
                        )
                        for s in sub["should"]
                    ):
                        return False
                elif not _FakeCollection._matches_search_compound(doc, sub):
                    return False
        return True

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> _FakeCursor:
        self.aggregate_pipelines.append(deepcopy(pipeline))
        first = pipeline[0]
        if "$vectorSearch" in first:
            vs = first["$vectorSearch"]
            flt = vs.get("filter", {})
            limit = int(vs.get("limit", 20))
            matched = [d for d in self.docs if self._matches(d, flt)][:limit]
            return _FakeCursor(matched)
        if "$search" in first:
            if self.fail_text_search:
                raise OperationFailure("chunks_text index missing")
            sr = first["$search"]["compound"]
            query_terms = [
                t.lower()
                for m in sr.get("must", [])
                for t in str(m.get("text", {}).get("query", "")).split()
            ]
            matched = []
            for d in self.docs:
                if not self._matches_search_compound(d, sr):
                    continue
                txt = str(d.get("text", "")).lower()
                score = sum(1 for term in query_terms if term in txt)
                if score > 0:
                    copy_d = deepcopy(d)
                    copy_d["_text_score"] = score
                    matched.append(copy_d)
            matched.sort(key=lambda d: d["_text_score"], reverse=True)
            return _FakeCursor(matched)
        return _FakeCursor([])


class _FakeDB:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {
            "notebooks": _FakeCollection(),
            "sources": _FakeCollection(),
            "chunks": _FakeCollection(),
            "messages": _FakeCollection(),
            "usage": _FakeCollection(),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols[name]


class _FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] * 384 for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        _ = text
        return [1.0] * 384


class _FakeReranker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        self.calls.append((query, list(documents)))
        # Score higher whenever 'rerank-target' appears
        return [10.0 if "rerank-target" in doc else 1.0 for doc in documents]


class _ScriptedStreamProvider:
    def __init__(self, outcomes: dict[str, list[Any]] | None = None) -> None:
        self.outcomes = outcomes or {}
        self.prompts_seen: list[list[LLMMessage]] = []

    def is_configured(self, settings: Settings) -> bool:
        _ = settings
        return True

    async def generate_text(self, **kwargs: Any) -> str:
        _ = kwargs
        return ""

    async def stream_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        _ = (settings, thinking_level, temperature)
        self.prompts_seen.append(messages)
        queue = self.outcomes.get(model, [["Grounded [S1] answer [S99]."]])
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        for token in item:
            if isinstance(token, Exception):
                raise token
            yield str(token)


@pytest.fixture(autouse=True)
def _reset_sse_app_status():
    """Reset sse-starlette global exit event between separate asyncio.run() loops."""
    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


def _parse_sse_events(raw_body: str) -> list[tuple[str, Any]]:
    normalized = raw_body.replace("\r\n", "\n").replace("\r", "\n")
    events: list[tuple[str, Any]] = []
    for block in normalized.split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if not line or line.startswith(":"):
                continue
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_pipeline_builders_omit_empty_branches_and_rrf_dedupe_cap_backfill() -> None:
    """Atlas filters omit empty OR branches; RRF dedupes hashes and caps+backfills sources."""
    assert build_vector_search_pipeline(
        notebook_id="nb-1",
        source_ids=[],
        toggles=[],
        query_vector=[0.1],
        num_candidates=10,
        limit=5,
    ) == []
    assert build_text_search_pipeline(
        notebook_id="nb-1",
        source_ids=[],
        toggles=[],
        query_text="hello",
        limit=5,
    ) == []

    # Checked-only omits $or and is_ephemeral branch
    vec_checked = build_vector_search_pipeline(
        notebook_id="nb-1",
        source_ids=["src-1"],
        toggles=[],
        query_vector=[0.1],
        num_candidates=10,
        limit=5,
    )
    assert "$or" not in vec_checked[0]["$vectorSearch"]["filter"]["$and"][1]

    # Both checked + toggles includes $or with both branches
    vec_both = build_vector_search_pipeline(
        notebook_id="nb-1",
        source_ids=["src-1"],
        toggles=["hn"],
        query_vector=[0.1],
        num_candidates=10,
        limit=5,
    )
    assert "$or" in vec_both[0]["$vectorSearch"]["filter"]["$and"][1]

    txt_checked = build_text_search_pipeline(
        notebook_id="nb-1",
        source_ids=["src-1"],
        toggles=[],
        query_text="attention",
        limit=5,
    )
    assert len(txt_checked[0]["$search"]["compound"]["filter"]) == 2

    # RRF dedupe on text_hash sums scores across vector and text ranks
    v_docs = [
        {"_id": "1", "source_id": "s1", "text_hash": "h1", "text": "A"},
        {"_id": "2", "source_id": "s1", "text_hash": "h2", "text": "B"},
        {"_id": "3", "source_id": "s1", "text_hash": "h3", "text": "C"},
        {"_id": "4", "source_id": "s2", "text_hash": "h4", "text": "D"},
    ]
    t_docs = [
        {"_id": "1t", "source_id": "s1", "text_hash": "h1", "text": "A"},
        {"_id": "4t", "source_id": "s2", "text_hash": "h4", "text": "D"},
    ]
    fused = fuse_rrf_and_dedupe(v_docs, t_docs, rrf_k=60)
    assert [d["text_hash"] for d in fused][:2] == ["h1", "h4"]

    # Source cap=2 first takes 2 from s1 + 1 from s2, then backfills s1's 3rd to reach top_k=4
    capped = select_top_with_source_cap_and_backfill(
        [
            {"source_id": "s1", "id": 1},
            {"source_id": "s1", "id": 2},
            {"source_id": "s1", "id": 3},
            {"source_id": "s2", "id": 4},
        ],
        top_k=4,
        max_per_source=2,
    )
    assert [d["id"] for d in capped] == [1, 2, 4, 3]


def test_hybrid_retrieval_research_vs_optimised_and_partial_atlas_fallback() -> None:
    """Research mode reranks via CrossEncoder; Optimised skips rerank; partial $search errors survive."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"RETRIEVAL_TOP_K": "5", "MAX_CHUNKS_PER_SOURCE": "4"},
    )

    async def _run() -> None:
        db = _FakeDB()
        await db["chunks"].insert_one(
            {
                "_id": "c1",
                "notebook_id": "nb-1",
                "source_id": "src-1",
                "source_type": "pdf",
                "is_ephemeral": False,
                "locator": {"page": 2},
                "title": "Paper A",
                "text": "General introduction paragraph.",
                "text_hash": "th-1",
            }
        )
        await db["chunks"].insert_one(
            {
                "_id": "c2",
                "notebook_id": "nb-1",
                "source_id": "src-1",
                "source_type": "pdf",
                "is_ephemeral": False,
                "locator": {"page": 4},
                "title": "Paper A",
                "text": "Contains rerank-target crucial experimental equation.",
                "text_hash": "th-2",
            }
        )

        embedder = _FakeEmbedder()
        reranker = _FakeReranker()

        res_opt = await retrieve_hybrid_chunks(
            db=db,
            settings=settings,
            notebook_id="nb-1",
            query="experimental equation",
            source_ids=["src-1"],
            toggles=[],
            mode="optimised",
            embedder=embedder,
            reranker=reranker,
        )
        assert res_opt.reranked is False
        assert len(reranker.calls) == 0
        assert len(res_opt.citations) == 2

        res_res = await retrieve_hybrid_chunks(
            db=db,
            settings=settings,
            notebook_id="nb-1",
            query="experimental equation",
            source_ids=["src-1"],
            toggles=[],
            mode="research",
            embedder=embedder,
            reranker=reranker,
        )
        assert res_res.reranked is True
        assert len(reranker.calls) == 1
        assert res_res.citations[0].locator == {"page": 4}

        # Simulate missing Atlas full-text index: $vectorSearch still delivers results
        db["chunks"].fail_text_search = True
        res_partial = await retrieve_hybrid_chunks(
            db=db,
            settings=settings,
            notebook_id="nb-1",
            query="experimental",
            source_ids=["src-1"],
            toggles=[],
            mode="research",
            embedder=embedder,
            reranker=reranker,
        )
        assert len(res_partial.citations) == 2
        assert len(res_partial.warnings) == 1

    asyncio.run(_run())


def test_research_sse_citations_strip_unknown_and_messages_persistence() -> None:
    """SSE streams trace, page citations, tokens, strips invalid [S99] on save, and strips old cites in history."""
    assert sanitize_response_citations("Claim [S1] and bad [S99].", {"S1"}) == "Claim [S1] and bad."
    assert strip_all_citation_ids("Earlier [S1] point [S2].") == "Earlier point."

    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "APP_TOKEN": "tok",
            "GEMINI_API_KEY": "g-key",
            "CHAIN_RESEARCH": "gemini:gemini-4-hydrogen",
            "HISTORY_TURNS": "4",
        },
    )
    db = _FakeDB()
    provider = _ScriptedStreamProvider(
        {
            "gemini-4-hydrogen": [
                ["The finding is on page 4 [S1]", " with hallucination [S99]."],
                ["Follow-up grounded [S1]."],
            ]
        }
    )

    async def _seed_and_run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Research NB", "created_at": utc_now()}
        )
        await db["sources"].insert_one(
            {"_id": "src-pdf", "notebook_id": "nb-1", "type": "pdf", "title": "Paper.pdf"}
        )
        await db["sources"].insert_one(
            {"_id": "src-other-nb", "notebook_id": "nb-2", "type": "pdf", "title": "Secret.pdf"}
        )
        await db["chunks"].insert_one(
            {
                "_id": "ch-1",
                "notebook_id": "nb-1",
                "source_id": "src-pdf",
                "source_type": "pdf",
                "is_ephemeral": False,
                "locator": {"page": 4},
                "title": "Paper.pdf",
                "text": "Attention improves throughput by 3x.",
                "text_hash": "h-p4",
            }
        )

        app = create_app(settings)
        router = LLMRouter(
            settings=settings,
            db=db,
            providers={"gemini": provider},
            backoff_sec=0.0,
        )
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_llm_router] = lambda: router
        app.dependency_overrides[get_query_embedder] = lambda: _FakeEmbedder()
        app.dependency_overrides[get_query_reranker] = lambda: _FakeReranker()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/notebooks/nb-1/research",
                json={
                    "question": "What does page 4 say?",
                    "mode": "research",
                    "source_ids": ["src-pdf", "src-other-nb"],
                    "toggles": [],
                },
            )
            assert resp.status_code == 200
            events = _parse_sse_events(resp.text)
            assert events[0][0] == "trace" and events[0][1]["status"] == "start"
            event_names = [name for name, _ in events]
            assert "sources" in event_names
            assert "token" in event_names
            assert event_names[-1] == "done"

            sources_payload = next(d for n, d in events if n == "sources")
            assert len(sources_payload) == 1
            assert sources_payload[0]["sid"] == "S1"
            assert sources_payload[0]["locator"] == {"page": 4}

            done_payload = events[-1][1]
            assert done_payload["model"] == "gemini:gemini-4-hydrogen"

            # Verify cross-notebook src-other-nb was excluded before retrieval
            last_vec_filter = db["chunks"].aggregate_pipelines[-2][0]["$vectorSearch"]["filter"]
            assert "src-other-nb" not in json.dumps(last_vec_filter)

            # Verify GET /messages strips [S99] before save while keeping [S1]
            msgs_resp = await client.get("/notebooks/nb-1/messages")
            assert msgs_resp.status_code == 200
            msgs = msgs_resp.json()["messages"]
            assert len(msgs) == 2
            assert msgs[1]["content"] == "The finding is on page 4 [S1] with hallucination."
            assert len(msgs[1]["citations"]) == 1

            # Second turn: verify prior [S1] was stripped from history sent to LLM
            resp2 = await client.post(
                "/notebooks/nb-1/research",
                json={
                    "question": "Summarize that",
                    "mode": "research",
                    "source_ids": ["src-pdf"],
                    "toggles": [],
                },
            )
            assert resp2.status_code == 200
            hist_messages = provider.prompts_seen[-1]
            assistant_hist = [m.content for m in hist_messages if m.role == "assistant"]
            assert assistant_hist and "[S1]" not in assistant_hist[0]

    asyncio.run(_seed_and_run())


def test_research_sse_forced_429_fallback_and_rate_limited_event() -> None:
    """Forced 429 before first token falls back cleanly; all failing emits SSE rate_limited."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "APP_TOKEN": "tok",
            "GEMINI_API_KEY": "g-key",
            "GROQ_API_KEY": "q-key",
            "CHAIN_RESEARCH": "gemini:gemini-4-hydrogen,groq:openai/gpt-oss-120b",
        },
    )
    db = _FakeDB()
    provider = _ScriptedStreamProvider(
        {
            "gemini-4-hydrogen": [
                ProviderCallError(429, "quota", retry_after=30),
                ProviderCallError(429, "quota again", retry_after=30),
            ],
            "openai/gpt-oss-120b": [
                ["Fallback answer [S1]."],
                ProviderCallError(429, "groq down", retry_after=20),
            ],
        }
    )

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Fallback NB", "created_at": utc_now()}
        )
        await db["sources"].insert_one(
            {"_id": "src-1", "notebook_id": "nb-1", "type": "text", "title": "Note"}
        )
        await db["chunks"].insert_one(
            {
                "_id": "ch-1",
                "notebook_id": "nb-1",
                "source_id": "src-1",
                "source_type": "text",
                "is_ephemeral": False,
                "locator": {"section": 1},
                "title": "Note",
                "text": "Fallback test content.",
                "text_hash": "h-fb",
            }
        )

        app = create_app(settings)
        router = LLMRouter(
            settings=settings,
            db=db,
            providers={"gemini": provider, "groq": provider},
            backoff_sec=0.0,
        )
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_llm_router] = lambda: router
        app.dependency_overrides[get_query_embedder] = lambda: _FakeEmbedder()
        app.dependency_overrides[get_query_reranker] = lambda: _FakeReranker()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/notebooks/nb-1/research",
                json={"question": "Test fallback", "mode": "research", "source_ids": ["src-1"], "toggles": []},
            )
            assert resp.status_code == 200
            events = _parse_sse_events(resp.text)
            assert any(n == "trace" and d.get("step") == "fallback" for n, d in events)
            assert events[-1][0] == "done"
            assert events[-1][1]["model"] == "groq:openai/gpt-oss-120b"

            # Next call: gemini is in cooldown, groq throws 429 -> emits SSE error rate_limited
            resp2 = await client.post(
                "/notebooks/nb-1/research",
                json={"question": "All down", "mode": "research", "source_ids": ["src-1"], "toggles": []},
            )
            events2 = _parse_sse_events(resp2.text)
            err = next(d for n, d in events2 if n == "error")
            assert err["code"] == "rate_limited"
            assert err["retry_after"] == 20

    asyncio.run(_run())


def test_research_sse_aborts_on_client_disconnect() -> None:
    """When request.is_disconnected() returns True mid-stream, SSE aborts without saving incomplete turns."""
    from app.routes.research import stream_research
    from app.schemas import ResearchRequest

    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"GEMINI_API_KEY": "g-key", "CHAIN_RESEARCH": "gemini:gemini-4-hydrogen"},
    )
    db = _FakeDB()
    provider = _ScriptedStreamProvider(
        {"gemini-4-hydrogen": [["first ", "second ", "third"]]}
    )

    class _DisconnectRequest:
        def __init__(self) -> None:
            self._checks = 0

        async def is_disconnected(self) -> bool:
            self._checks += 1
            # Disconnect after the first yielded token
            return self._checks >= 4

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "DC NB", "created_at": utc_now()}
        )
        router = LLMRouter(
            settings=settings,
            db=db,
            providers={"gemini": provider},
            backoff_sec=0.0,
        )
        req = _DisconnectRequest()
        sse_resp = await stream_research(
            notebook_id="nb-1",
            payload=ResearchRequest(
                question="Abort me", mode="optimised", source_ids=[], toggles=[]
            ),
            request=req,  # type: ignore[arg-type]
            _="tok",
            db=db,
            settings=settings,
            llm_router=router,
            embedder=_FakeEmbedder(),
            reranker=_FakeReranker(),
        )
        emitted = []
        async for ev in sse_resp.body_iterator:
            emitted.append(ev)

        # Must abort before emitting done or saving incomplete messages
        assert len(db["messages"].docs) == 0
        assert not any(getattr(e, "event", None) == "done" for e in emitted)

    asyncio.run(_run())
