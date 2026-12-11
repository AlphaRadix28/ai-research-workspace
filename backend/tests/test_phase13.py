"""Phase 13 tests: Disagreement, Timeline, Audio, Slides, Consensus SSE, and Eval benchmark."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from app.auth import verify_app_token  # noqa: E402
from app.config import ThinkingLevel, get_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.research import (  # noqa: E402
    get_llm_router,
    get_query_embedder,
    get_query_reranker,
)
from app.routes.studio import get_studio_llm_router, get_studio_reranker  # noqa: E402
from app.schemas import (  # noqa: E402
    AudioDialogueTurn,
    AudioPayload,
    Citation,
    ConsensusPayload,
    DisagreementItem,
    DisagreementPayload,
    SlideItem,
    SlidesPayload,
    TimelineEventItem,
    TimelinePayload,
    utc_now,
)
from app.services.llm import LLMStreamEvent  # noqa: E402
from eval_retrieval import run_benchmark  # noqa: E402


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, field: str, direction: int) -> "_FakeCursor":
        self._docs.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        return self

    def limit(self, count: int) -> "_FakeCursor":
        if count >= 0:
            self._docs = self._docs[:count]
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

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> _FakeCursor:
        source_filter: dict[str, Any] = {}
        for stage in pipeline:
            if "$match" in stage:
                source_filter = stage["$match"]
                break
        matched = [d for d in self.docs if self._matches(d, source_filter)]
        for i, doc in enumerate(matched):
            doc.setdefault("score", 1.0 - i * 0.05)
        return _FakeCursor(matched)


class _FakeDB:
    def __init__(self) -> None:
        self.collections: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self.collections:
            self.collections[name] = _FakeCollection()
        return self.collections[name]


class _StretchLLMRouter:
    async def stream_text(self, *_args: Any, **_kwargs: Any):
        yield LLMStreamEvent(type="selected", provider="gemini", model="gemini-2.5-pro")
        yield LLMStreamEvent(
            type="token",
            provider="gemini",
            model="gemini-2.5-pro",
            text="PagedAttention trims memory waste [S1].",
        )
        yield LLMStreamEvent(type="done", provider="gemini", model="gemini-2.5-pro")

    async def generate_structured(
        self,
        prompt: Any,
        *,
        response_model: Any,
        mode: str = "fast",
        thinking_level: ThinkingLevel | None = None,
        temperature: float = 0.2,
    ) -> tuple[Any, dict[str, Any]]:
        if response_model is DisagreementPayload:
            return (
                DisagreementPayload(
                    items=[
                        DisagreementItem(
                            claim="Recomputation vs CPU swap during KV exhaustion",
                            side_a="Recompute KV blocks on demand to avoid PCIe overhead.",
                            cites_a=["S1", "S99"],
                            side_b="Swap cold sequences to host RAM for burst predictability.",
                            cites_b=["S2"],
                        )
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is TimelinePayload:
            return (
                TimelinePayload(
                    events=[
                        TimelineEventItem(
                            date="2023-09",
                            event="vLLM introduces PagedAttention virtual KV block tables.",
                            citation="S1",
                        ),
                        TimelineEventItem(
                            date="2024-07",
                            event="Unknown invented citation stripped.",
                            citation="S99",
                        ),
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is AudioPayload:
            return (
                AudioPayload(
                    turns=[
                        AudioDialogueTurn(speaker="A", text="Let's examine KV block paging."),
                        AudioDialogueTurn(speaker="B", text="It removes 60% HBM fragmentation."),
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is SlidesPayload:
            return (
                SlidesPayload(
                    slides=[
                        SlideItem(
                            title="KV-Cache Paging Overview",
                            bullets=["Non-contiguous block tables", "High concurrency"],
                            notes="Show block table diagram.",
                            citations=["S1", "S99"],
                        )
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is ConsensusPayload:
            return (
                ConsensusPayload(
                    verdict="Broad agreement that paged blocks improve serving utilization.",
                    pros=["Eliminates contiguous slab waste"],
                    cons=["Requires scheduler watermark tuning"],
                    links=["https://invented.example/ignored"],
                    item_count=99,
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        raise AssertionError(f"Unexpected schema {response_model}")


class _StubEmbedder:
    def embed_query(self, _text: str) -> list[float]:
        return [0.1] * 8


def _seed_db() -> tuple[_FakeDB, str, str]:
    db = _FakeDB()
    nb_id = "nb-stretch-1"
    asyncio.run(
        db["notebooks"].insert_one(
            {"_id": nb_id, "title": "Stretch Suite", "created_at": utc_now()}
        )
    )
    asyncio.run(
        db["sources"].insert_one(
            {
                "_id": "src-1",
                "notebook_id": nb_id,
                "type": "arxiv",
                "title": "vLLM Paper",
                "url": "https://arxiv.org/abs/2309.06180",
                "status": "ready",
                "created_at": utc_now(),
            }
        )
    )
    asyncio.run(
        db["chunks"].insert_one(
            {
                "_id": "chk-1",
                "notebook_id": nb_id,
                "source_id": "src-1",
                "source_type": "arxiv",
                "title": "vLLM Paper",
                "url": "https://arxiv.org/abs/2309.06180",
                "text": "PagedAttention cuts contiguous memory waste by 60-80%.",
                "locator": {"page": 4},
                "locator_key": "p4",
                "is_ephemeral": False,
                "embedding": [0.1] * 8,
            }
        )
    )
    asyncio.run(
        db["chunks"].insert_one(
            {
                "_id": "chk-2",
                "notebook_id": nb_id,
                "source_id": "src-1",
                "source_type": "arxiv",
                "title": "vLLM Paper",
                "url": "https://arxiv.org/abs/2309.06180",
                "text": "Scheduler preempts via recomputation or CPU swap.",
                "locator": {"page": 8},
                "locator_key": "p8",
                "is_ephemeral": False,
                "embedding": [0.1] * 8,
            }
        )
    )
    return db, nb_id, "src-1"


async def _req(
    app: Any, method: str, path: str, json_body: dict[str, Any] | None = None
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, json=json_body)


def test_phase13_stretch_studio_artifacts_and_sanitization() -> None:
    get_settings.cache_clear()
    db, nb_id, src_id = _seed_db()
    router = _StretchLLMRouter()

    app = create_app()
    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_studio_llm_router] = lambda: router
    app.dependency_overrides[get_studio_reranker] = lambda: None

    # Disagreement Finder
    d_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/disagreement", {"source_ids": [src_id]})
    )
    assert d_res.status_code == 200, d_res.text
    assert d_res.json()["data"]["items"][0]["cites_a"] == ["S1"]  # S99 stripped
    assert d_res.json()["data"]["items"][0]["cites_b"] == ["S2"]

    # Timeline
    t_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/timeline", {"source_ids": [src_id]})
    )
    assert t_res.status_code == 200, t_res.text
    events = t_res.json()["data"]["events"]
    assert events[0]["citation"] == "S1"
    assert events[1]["citation"] == ""  # S99 stripped

    # Audio Overview (A | B)
    a_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/audio", {"source_ids": [src_id]})
    )
    assert a_res.status_code == 200, a_res.text
    assert [t["speaker"] for t in a_res.json()["data"]["turns"]] == ["A", "B"]

    # Slides
    s_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/slides", {"source_ids": [src_id]})
    )
    assert s_res.status_code == 200, s_res.text
    assert s_res.json()["data"]["slides"][0]["citations"] == ["S1"]


def test_phase13_consensus_sse_and_message_persistence() -> None:
    get_settings.cache_clear()
    db, nb_id, src_id = _seed_db()
    router = _StretchLLMRouter()

    app = create_app()
    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_llm_router] = lambda: router
    app.dependency_overrides[get_query_embedder] = lambda: _StubEmbedder()
    app.dependency_overrides[get_query_reranker] = lambda: None

    res = asyncio.run(
        _req(
            app,
            "POST",
            f"/notebooks/{nb_id}/research",
            {"question": "Why does PagedAttention help?", "mode": "research", "source_ids": [src_id]},
        )
    )
    assert res.status_code == 200, res.text
    assert "event: consensus" in res.text

    msg_res = asyncio.run(_req(app, "GET", f"/notebooks/{nb_id}/messages"))
    assert msg_res.status_code == 200
    assistant_msgs = [m for m in msg_res.json()["messages"] if m["role"] == "assistant"]
    assert len(assistant_msgs) == 1
    consensus = assistant_msgs[0]["consensus"]
    assert consensus is not None
    assert consensus["item_count"] == 2  # Never uses hallucinated item_count=99
    assert consensus["links"] == ["https://arxiv.org/abs/2309.06180"]


def test_phase13_retrieval_eval_benchmark() -> None:
    summary = run_benchmark(k=3)
    assert summary["questions"] == 10
    assert summary["hit_at_1"] >= 0.8
    assert summary["hit_at_3"] == 1.0
    assert summary["avg_retrieve_ms"] >= 0.0
    assert summary["avg_rerank_ms"] >= 0.0

    cli = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "eval_retrieval.py"), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(cli.stdout)
    assert parsed["questions"] == 10
    assert parsed["hit_at_3"] == 1.0
