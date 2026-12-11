"""Phase 11 tests: Study Studio suite (Report, Flashcards, Quiz, Data Table), exports & note saving."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
import sys
from typing import Any

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import Settings, ThinkingLevel, get_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.studio import get_studio_llm_router, get_studio_reranker  # noqa: E402
from app.schemas import (  # noqa: E402
    FlashcardItem,
    FlashcardsPayload,
    QuizPayload,
    QuizQuestion,
    ReportPayload,
    TablePayload,
    TableRowItem,
    utc_now,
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
        for idx, doc in enumerate(self.docs):
            if self._matches(doc, filt):
                if "$set" in update:
                    self.docs[idx].update(deepcopy(update["$set"]))
                return
        if upsert:
            new_doc = deepcopy(filt)
            new_doc.update(deepcopy(update.get("$set", {})))
            self.docs.append(new_doc)

    async def count_documents(self, filt: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, filt))


class _FakeDB:
    def __init__(self) -> None:
        self.collections: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self.collections:
            self.collections[name] = _FakeCollection()
        return self.collections[name]


class _RecordingStudyLLMRouter:
    """Fake LLMRouter recording mode/thinking_level and returning schema-validated Studio outputs."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def generate_structured(
        self,
        prompt: Any,
        *,
        response_model: Any,
        mode: str = "fast",
        thinking_level: ThinkingLevel | None = None,
        temperature: float = 0.2,
    ) -> tuple[Any, dict[str, Any]]:
        prompt_text = "\n".join(
            [
                str(getattr(prompt, "system_prompt", "")),
                str(getattr(prompt, "user_prompt", "")),
                *[str(b) for b in (getattr(prompt, "context_blocks", []) or [])],
            ]
        )
        self.calls.append(
            {
                "schema": response_model.__name__,
                "mode": mode,
                "thinking_level": thinking_level,
                "prompt": prompt_text,
            }
        )

        if response_model is ReportPayload:
            kind = "FAQ" if "faq" in prompt_text.lower() else "Briefing"
            return (
                ReportPayload(
                    title=f"Architecture {kind}",
                    markdown="## Summary\nTransformers scale throughput cleanly [S1], while SSMs cut KV cache memory [S99].",
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is FlashcardsPayload:
            return (
                FlashcardsPayload(
                    cards=[
                        FlashcardItem(
                            front="What reduces KV-cache memory in long-context decoding?",
                            back="State Space Models maintain constant recurrent state [S2].",
                            citation="S2",
                        ),
                        FlashcardItem(
                            front="Does an invented citation survive sanitization?",
                            back="Unknown citations must be stripped.",
                            citation="S99",
                        ),
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is QuizPayload:
            return (
                QuizPayload(
                    questions=[
                        QuizQuestion(
                            question="Which property differentiates Transformers from pure SSMs?",
                            options=[
                                "Quadratic attention over context [S1]",
                                "Fixed 1-byte weights",
                                "Zero GPU memory usage",
                                "Manual tokenization during decoding",
                            ],
                            answer_index=0,
                            explanation="Attention scales quadratically with sequence length [S1].",
                            citation="S1",
                        )
                    ]
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        if response_model is TablePayload:
            return (
                TablePayload(
                    columns=["Model", "Context Window (k)", "Throughput (tok/s)"],
                    rows=[
                        TableRowItem(
                            cells=["Transformer-Base", "128", "420"],
                            citations=["S1", "S99"],
                        ),
                        TableRowItem(
                            cells=["SSM-Hybrid", "512", "890"],
                            citations=["S2"],
                        ),
                    ],
                ),
                {"model": "gemini:gemini-2.5-flash"},
            )
        raise AssertionError(f"Unexpected schema {response_model}")


def _seed_db() -> tuple[_FakeDB, str, str]:
    db = _FakeDB()
    nb_id = "nb-study-1"
    asyncio.run(
        db["notebooks"].insert_one(
            {
                "_id": nb_id,
                "name": "Study Notebook",
                "created_at": utc_now(),
                "updated_at": utc_now(),
            }
        )
    )
    asyncio.run(
        db["sources"].insert_one(
            {
                "_id": "src-pdf-1",
                "notebook_id": nb_id,
                "type": "pdf",
                "title": "Transformer Scaling Paper",
                "status": "ready",
                "metadata": {},
                "created_at": utc_now(),
            }
        )
    )
    asyncio.run(
        db["chunks"].insert_one(
            {
                "_id": "chk-1",
                "notebook_id": nb_id,
                "source_id": "src-pdf-1",
                "source_title": "Transformer Scaling Paper",
                "text": "Attention exhibits quadratic complexity with 420 tok/s baseline throughput.",
                "locator": {"page": 2},
                "locator_key": "p2",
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
                "source_id": "src-pdf-1",
                "source_title": "Transformer Scaling Paper",
                "text": "State Space Models maintain constant memory and reach 890 tok/s.",
                "locator": {"page": 5},
                "locator_key": "p5",
                "is_ephemeral": False,
                "embedding": [0.1] * 8,
            }
        )
    )
    return db, nb_id, "src-pdf-1"


async def _req(
    app: Any,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, json=json_body)


def test_phase11_reports_kind_caching_and_citation_stripping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_settings.cache_clear()
    db, nb_id, src_id = _seed_db()
    fake_router = _RecordingStudyLLMRouter()

    app = create_app()
    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_studio_llm_router] = lambda: fake_router
    app.dependency_overrides[get_studio_reranker] = lambda: None

    # Generate briefing report
    res1 = asyncio.run(
        _req(
            app,
            "POST",
            f"/notebooks/{nb_id}/studio/report",
            {"source_ids": [src_id], "report_kind": "briefing"},
        )
    )
    assert res1.status_code == 200, res1.text
    art1 = res1.json()
    assert art1["type"] == "report"
    assert art1["data"]["title"] == "Architecture Briefing"
    # Invented [S99] citation must be stripped from markdown while [S1] remains
    assert "[S1]" in art1["data"]["markdown"]
    assert "[S99]" not in art1["data"]["markdown"]
    assert len(fake_router.calls) == 1
    assert fake_router.calls[0]["mode"] == "studio"

    # Same request hits deterministic cache without calling LLM again
    res1_cached = asyncio.run(
        _req(
            app,
            "POST",
            f"/notebooks/{nb_id}/studio/report",
            {"source_ids": [src_id], "report_kind": "briefing"},
        )
    )
    assert res1_cached.status_code == 200
    assert res1_cached.json()["id"] == art1["id"]
    assert len(fake_router.calls) == 1

    # Changing report_kind to faq produces distinct cache_key and new artifact
    res2 = asyncio.run(
        _req(
            app,
            "POST",
            f"/notebooks/{nb_id}/studio/report",
            {"source_ids": [src_id], "report_kind": "faq"},
        )
    )
    assert res2.status_code == 200
    art2 = res2.json()
    assert art2["id"] != art1["id"]
    assert art2["cache_key"] != art1["cache_key"]
    assert art2["data"]["title"] == "Architecture FAQ"
    assert len(fake_router.calls) == 2


def test_phase11_flashcards_quiz_table_and_artifact_reload() -> None:
    get_settings.cache_clear()
    db, nb_id, src_id = _seed_db()
    fake_router = _RecordingStudyLLMRouter()

    app = create_app()
    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_studio_llm_router] = lambda: fake_router
    app.dependency_overrides[get_studio_reranker] = lambda: None

    # Flashcards
    fc_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/flashcards", {"source_ids": [src_id]})
    )
    assert fc_res.status_code == 200, fc_res.text
    cards = fc_res.json()["data"]["cards"]
    assert len(cards) == 2
    assert cards[0]["citation"] == "S2"
    assert cards[1]["citation"] == ""  # Invalid S99 stripped

    # Quiz
    quiz_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/quiz", {"source_ids": [src_id]})
    )
    assert quiz_res.status_code == 200, quiz_res.text
    questions = quiz_res.json()["data"]["questions"]
    assert len(questions) == 1
    assert questions[0]["answer_index"] == 0
    assert questions[0]["citation"] == "S1"

    # Data Table
    table_res = asyncio.run(
        _req(app, "POST", f"/notebooks/{nb_id}/studio/table", {"source_ids": [src_id]})
    )
    assert table_res.status_code == 200, table_res.text
    table_data = table_res.json()["data"]
    assert table_data["columns"] == ["Model", "Context Window (k)", "Throughput (tok/s)"]
    assert table_data["rows"][0]["citations"] == ["S1"]  # S99 stripped
    assert table_data["rows"][1]["citations"] == ["S2"]

    # Reload via GET /artifacts
    all_arts = asyncio.run(_req(app, "GET", f"/notebooks/{nb_id}/artifacts"))
    assert all_arts.status_code == 200
    types_returned = {a["type"] for a in all_arts.json()["artifacts"]}
    assert {"flashcards", "quiz", "table"}.issubset(types_returned)

    table_only = asyncio.run(_req(app, "GET", f"/notebooks/{nb_id}/artifacts?type=table"))
    assert table_only.status_code == 200
    assert len(table_only.json()["artifacts"]) == 1


def test_phase11_save_answer_as_note_source() -> None:
    get_settings.cache_clear()
    db, nb_id, _ = _seed_db()

    app = create_app()
    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: db

    res = asyncio.run(
        _req(
            app,
            "POST",
            f"/notebooks/{nb_id}/sources",
            {
                "type": "note",
                "title": "Saved Scaling Takeaways",
                "content": "SSMs cut KV cache growth on long sequences.",
            },
        )
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["type"] == "note"
    assert body["title"] == "Saved Scaling Takeaways"
    assert body["status"] == "queued"
    stored_src = asyncio.run(db["sources"].find_one({"_id": body["id"]}))
    assert stored_src is not None
    assert stored_src["raw_text"] == "SSMs cut KV cache growth on long sequences."
    assert asyncio.run(db["jobs"].count_documents({"source_id": body["id"]})) == 1
