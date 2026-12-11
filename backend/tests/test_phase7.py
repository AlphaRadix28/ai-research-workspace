"""Phase 7 tests: query planner, parallel fetchers, arXiv lock, 24h cache, live ranking & SSE."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, AsyncIterator

import httpx
import pytest
from sse_starlette.sse import AppStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import Settings, ThinkingLevel, load_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.research import (  # noqa: E402
    get_fetcher_transports,
    get_llm_router,
    get_query_embedder,
    get_query_reranker,
)
from app.schemas import utc_now  # noqa: E402
from app.services import fetchers as fetchers_mod  # noqa: E402
from app.services.fetchers import LiveDocument, _fetch_arxiv, run_parallel_fetchers  # noqa: E402
from app.services.live_ranking import (  # noqa: E402
    persist_ephemeral_chunks,
    prepare_and_rank_live_chunks,
)
from app.services.llm import LLMMessage, LLMRouter, ProviderCallError  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_sse_app_status():
    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


class _FakeUpdateResult:
    def __init__(self, modified_count: int) -> None:
        self.modified_count = modified_count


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
    ) -> _FakeUpdateResult:
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
                return _FakeUpdateResult(1)
        if upsert:
            doc = deepcopy(filt)
            if "$setOnInsert" in update:
                doc.update(deepcopy(update["$setOnInsert"]))
            if "$set" in update:
                doc.update(deepcopy(update["$set"]))
            self.docs.append(doc)
            return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        _ = ordered
        for op in ops:
            await self.update_one(op._filter, op._doc, upsert=op._upsert)

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> _FakeCursor:
        self.aggregate_pipelines.append(deepcopy(pipeline))
        first = pipeline[0]
        if "$vectorSearch" in first:
            flt = first["$vectorSearch"].get("filter", {})
            limit = int(first["$vectorSearch"].get("limit", 20))
            return _FakeCursor([d for d in self.docs if self._matches(d, flt)][:limit])
        return _FakeCursor([])


class _FakeDB:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {
            "notebooks": _FakeCollection(),
            "sources": _FakeCollection(),
            "chunks": _FakeCollection(),
            "messages": _FakeCollection(),
            "url_cache": _FakeCollection(),
            "usage": _FakeCollection(),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection()
        return self._cols[name]


class _CountingEmbedder:
    def __init__(self) -> None:
        self.embed_doc_calls: list[list[str]] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.embed_doc_calls.append(list(texts))
        out: list[list[float]] = []
        for t in texts:
            vec = [0.0] * 384
            # Put stronger signal when target term appears
            vec[0] = 0.99 if "vector-match-target" in t.lower() else 0.1
            vec[1] = 0.1
            out.append(vec)
        return out

    def embed_query(self, text: str) -> list[float]:
        _ = text
        vec = [0.0] * 384
        vec[0] = 1.0
        return vec


class _IdentityReranker:
    def rerank(self, query: str, documents: list[str]) -> list[float]:
        _ = query
        return [float(len(documents) - i) for i in range(len(documents))]


class _ScriptedLLMProvider:
    def __init__(self) -> None:
        self.generate_outcomes: list[Any] = []
        self.stream_outcomes: list[Any] = []
        self.prompts: list[list[LLMMessage]] = []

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
        _ = (settings, model, thinking_level, response_model, temperature)
        self.prompts.append(messages)
        outcome = self.generate_outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return str(outcome)

    async def stream_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        _ = (settings, model, thinking_level, temperature)
        self.prompts.append(messages)
        outcome = self.stream_outcomes.pop(0) if self.stream_outcomes else ["Answer [S1]."]
        if isinstance(outcome, Exception):
            raise outcome
        for tok in outcome:
            yield str(tok)


def _parse_sse(raw_body: str) -> list[tuple[str, Any]]:
    normalized = raw_body.replace("\r\n", "\n").replace("\r", "\n")
    out: list[tuple[str, Any]] = []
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
            out.append((ev_name, json.loads("\n".join(data_lines))))
    return out


def test_planner_endpoint_standalone_rewrite_indexed_only_and_fallback() -> None:
    """POST /plan strips old citations from history, allows [] indexed-only, and falls back on error."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "APP_TOKEN": "tok",
            "GEMINI_API_KEY": "g-key",
            "CHAIN_FAST": "gemini:gemini-3.5-flash-lite",
        },
    )
    db = _FakeDB()
    provider = _ScriptedLLMProvider()
    provider.generate_outcomes = [
        '{"queries":["FlashAttention IO complexity benchmarks","FlashAttention v2 speedup"],"sources":["web","arxiv","reddit"]}',
        '{"queries":[],"sources":["web"]}',
        ProviderCallError(429, "quota"),
    ]

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Plan NB", "created_at": utc_now()}
        )
        await db["messages"].insert_one(
            {
                "_id": "m-old",
                "notebook_id": "nb-1",
                "role": "assistant",
                "content": "We talked about FlashAttention [S1] earlier.",
                "citations": [],
                "trace": [],
                "created_at": utc_now(),
            }
        )

        app = create_app(settings)
        router = LLMRouter(
            settings=settings, db=db, providers={"gemini": provider}, backoff_sec=0.0
        )
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_llm_router] = lambda: router

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) Normal plan: filters sources to requested toggles, cleans [S1] from history
            r1 = await client.post(
                "/notebooks/nb-1/plan",
                json={"question": "How fast is it on A100?", "toggles": ["web", "arxiv"]},
            )
            assert r1.status_code == 200
            p1 = r1.json()
            assert p1["queries"][0] == "FlashAttention IO complexity benchmarks"
            assert p1["sources"] == ["web", "arxiv"]  # dropped unrequested 'reddit'
            assert "[S1]" not in provider.prompts[0][1].content

            # 2) Indexed-only route ([] queries clears sources cleanly)
            r2 = await client.post(
                "/notebooks/nb-1/plan",
                json={"question": "Summarize my uploaded PDF", "toggles": ["web"]},
            )
            assert r2.status_code == 200
            assert r2.json() == {"queries": [], "sources": []}

            # 3) Planner fails 429 -> graceful fallback to [question] + requested toggles
            r3 = await client.post(
                "/notebooks/nb-1/plan",
                json={"question": "Fallback query", "toggles": ["hn", "se"]},
            )
            assert r3.status_code == 200
            assert r3.json() == {"queries": ["Fallback query"], "sources": ["hn", "se"]}

    asyncio.run(_run())


def test_parallel_fetchers_tavily_cap_html_strip_cache_and_partial_failure() -> None:
    """Parallel fetchers enforce TAVILY_MAX_SEARCHES, strip HTML, hit 24h cache, and isolate failures."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "TAVILY_API_KEY": "tv-key",
            "TAVILY_MAX_SEARCHES": "2",
            "MAX_PAGE_CHARS": "120",
            "URL_CACHE_TTL_HOURS": "24",
        },
    )
    tavily_calls: list[dict[str, Any]] = []
    se_calls: list[str] = []
    hn_calls: list[str] = []

    def _tavily_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tavily_calls.append(body)
        if body.get("include_domains") == ["reddit.com"]:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Reddit Thread",
                            "url": "https://reddit.com/r/ml/1",
                            "content": "Reddit snippet only content",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Web Result",
                        "url": "https://example.com/post",
                        "raw_content": "X" * 200,
                        "content": "short",
                    }
                ]
            },
        )

    def _se_handler(request: httpx.Request) -> httpx.Response:
        se_calls.append(str(request.url))
        assert "filter=withbody" in str(request.url)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "title": "Asyncio &amp; Gather",
                        "link": "https://stackoverflow.com/q/1",
                        "body": "<p>Use <code>asyncio.gather</code> safely.</p>",
                    }
                ]
            },
        )

    def _hn_fail_handler(request: httpx.Request) -> httpx.Response:
        hn_calls.append(str(request.url))
        return httpx.Response(500, text="HN upstream outage")

    transports = {
        "web": httpx.MockTransport(_tavily_handler),
        "reddit": httpx.MockTransport(_tavily_handler),
        "se": httpx.MockTransport(_se_handler),
        "hn": httpx.MockTransport(_hn_fail_handler),
    }

    async def _run() -> None:
        db = _FakeDB()
        # 2 queries * {web, reddit} = 4 possible Tavily requests, must cap strictly at TAVILY_MAX_SEARCHES=2!
        res = await run_parallel_fetchers(
            queries=["query one", "query two"],
            sources=["web", "reddit", "se", "hn"],
            db=db,
            settings=settings,
            transports=transports,
        )
        assert len(tavily_calls) == 2
        assert any(t.step == "fetch:hn" and t.status == "warn" for t in res.traces)
        assert any(t.step == "fetch:se" and t.status == "ok" for t in res.traces)

        web_docs = [d for d in res.docs if d.source_type == "web"]
        reddit_docs = [d for d in res.docs if d.source_type == "reddit"]
        se_docs = [d for d in res.docs if d.source_type == "se"]
        assert len(web_docs) == 1 and len(web_docs[0].text) == 120
        assert len(reddit_docs) == 1 and reddit_docs[0].text == "Reddit snippet only content"
        assert len(se_docs) == 1 and "<p>" not in se_docs[0].text and "asyncio.gather" in se_docs[0].text

        # Second identical call hits 24h url_cache for web/reddit/se without calling HTTP transports
        before_tavily = len(tavily_calls)
        before_se = len(se_calls)
        res_cached = await run_parallel_fetchers(
            queries=["query one"],
            sources=["web", "reddit", "se"],
            db=db,
            settings=settings,
            transports=transports,
        )
        assert len(tavily_calls) == before_tavily
        assert len(se_calls) == before_se
        assert all("(cached)" in (t.detail or "") for t in res_cached.traces)

    asyncio.run(_run())


def test_arxiv_rate_lock_spaces_concurrent_calls_before_timeout() -> None:
    """Concurrent arXiv calls serialize under _ARXIV_LOCK and wait ARXIV_MIN_INTERVAL_SEC before timeout."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"ARXIV_MIN_INTERVAL_SEC": "3", "FETCH_TIMEOUT_SEC": "10"},
    )
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2501.00001</id>
        <title>Test Paper</title>
        <summary>Compact test abstract.</summary>
      </entry>
    </feed>"""
    dispatch_times: list[float] = []
    clock = [100.0]

    async def _fake_sleep(sec: float) -> None:
        clock[0] += sec

    def _arxiv_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        dispatch_times.append(clock[0])
        return httpx.Response(200, text=atom_xml)

    transport = httpx.MockTransport(_arxiv_handler)

    async def _run() -> None:
        fetchers_mod._LAST_ARXIV_CALL_AT = 0.0
        r1, r2 = await asyncio.gather(
            _fetch_arxiv(
                query="attention",
                settings=settings,
                transport=transport,
                now_fn=lambda: clock[0],
                sleep_fn=_fake_sleep,
            ),
            _fetch_arxiv(
                query="retrieval",
                settings=settings,
                transport=transport,
                now_fn=lambda: clock[0],
                sleep_fn=_fake_sleep,
            ),
        )
        assert len(r1) == 1 and r1[0].source_type == "arxiv"
        assert len(r2) == 1 and r2[0].url == "http://arxiv.org/abs/2501.00001"
        assert len(dispatch_times) == 2
        assert dispatch_times[1] - dispatch_times[0] >= 3.0

    asyncio.run(_run())


def test_in_memory_live_ranking_prefilter_cap_and_ephemeral_ttl_save() -> None:
    """Live chunks prefilter to MAX_NEW_CHUNKS before embedding and persist with 7d TTL."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"MAX_NEW_CHUNKS": "4", "EPH_CHUNK_TTL_DAYS": "7"},
    )
    docs = [
        LiveDocument(
            source_type="hn",
            title=f"Post {i}",
            url=f"https://news.ycombinator.com/item?id={i}",
            text=(
                "vector-match-target BM25 hybrid retrieval benchmark "
                if i < 3
                else f"unrelated gardening commentary item {i}"
            ),
            locator={"section": i},
        )
        for i in range(10)
    ]

    async def _run() -> None:
        db = _FakeDB()
        embedder = _CountingEmbedder()
        ranked = await prepare_and_rank_live_chunks(
            docs=docs,
            notebook_id="nb-1",
            query="hybrid retrieval benchmark",
            settings=settings,
            embedder=embedder,
        )
        # Only 4 shortlisted chunks should ever be embedded (never all 10)
        assert len(embedder.embed_doc_calls) == 1
        assert len(embedder.embed_doc_calls[0]) == 4
        assert len(ranked.bm25_ranked) == 4
        assert len(ranked.vector_ranked) == 4
        assert "vector-match-target" in ranked.vector_ranked[0]["text"]

        saved_count = await persist_ephemeral_chunks(
            db=db, chunks=ranked.persist_chunks, ttl_days=settings.eph_chunk_ttl_days
        )
        assert saved_count == 4
        assert len(db["chunks"].docs) == 4
        assert all(d["is_ephemeral"] is True and d.get("expires_at") is not None for d in db["chunks"].docs)

    asyncio.run(_run())


def test_research_sse_with_live_fetch_partial_failure_and_unchecked_toggle_isolation() -> None:
    """SSE merges in-memory live results cleanly, persists TTL chunks, and ignores them when toggles unchecked."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "APP_TOKEN": "tok",
            "GEMINI_API_KEY": "g-key",
            "TAVILY_API_KEY": "tv-key",
            "CHAIN_RESEARCH": "gemini:gemini-4-hydrogen",
            "CHAIN_FAST": "gemini:gemini-3.5-flash-lite",
        },
    )
    db = _FakeDB()
    provider = _ScriptedLLMProvider()
    provider.generate_outcomes = [
        '{"queries":["latest fastembed benchmark"],"sources":["web","hn"]}'
    ]
    provider.stream_outcomes = [
        ["Live web evidence shows 2x throughput [S1]."],
        ["No checked sources matched."],
    ]

    transports = {
        "web": httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "FastEmbed Benchmarks",
                            "url": "https://example.com/bench",
                            "raw_content": "vector-match-target latest fastembed benchmark gives 2x throughput.",
                        }
                    ]
                },
            )
        ),
        "hn": httpx.MockTransport(lambda _req: httpx.Response(503, text="HN down")),
    }

    async def _run() -> None:
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Live NB", "created_at": utc_now()}
        )

        app = create_app(settings)
        router = LLMRouter(
            settings=settings, db=db, providers={"gemini": provider}, backoff_sec=0.0
        )
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_llm_router] = lambda: router
        app.dependency_overrides[get_query_embedder] = lambda: _CountingEmbedder()
        app.dependency_overrides[get_query_reranker] = lambda: _IdentityReranker()
        app.dependency_overrides[get_fetcher_transports] = lambda: transports

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Turn 1: toggles=['web', 'hn'] -> hn fails (warn), web succeeds, cited as [S1]
            r1 = await client.post(
                "/notebooks/nb-1/research",
                json={
                    "question": "What is the latest fastembed throughput?",
                    "mode": "research",
                    "source_ids": [],
                    "toggles": ["web", "hn"],
                },
            )
            assert r1.status_code == 200
            ev1 = _parse_sse(r1.text)
            names1 = [n for n, _ in ev1]
            assert "plan" in names1
            assert any(n == "trace" and d.get("step") == "fetch:hn" and d.get("status") == "warn" for n, d in ev1)
            assert any(n == "trace" and d.get("step") == "fetch:web" and d.get("status") == "ok" for n, d in ev1)
            src1 = next(d for n, d in ev1 if n == "sources")
            assert len(src1) == 1 and src1[0]["source_type"] == "web"
            assert ev1[-1][0] == "done"

            # Wait briefly for background persist_ephemeral_chunks task to complete
            bg_tasks = list(getattr(app.state, "background_tasks", set()))
            if bg_tasks:
                await asyncio.gather(*bg_tasks)
            assert len(db["chunks"].docs) == 1
            assert db["chunks"].docs[0]["is_ephemeral"] is True

            # Turn 2: toggles=[] (unchecked!), source_ids=[] -> NEVER retrieves/cites stale ephemeral chunk!
            r2 = await client.post(
                "/notebooks/nb-1/research",
                json={
                    "question": "Recall the fastembed throughput number",
                    "mode": "research",
                    "source_ids": [],
                    "toggles": [],
                },
            )
            assert r2.status_code == 200
            ev2 = _parse_sse(r2.text)
            src2 = next(d for n, d in ev2 if n == "sources")
            assert src2 == []

    asyncio.run(_run())
