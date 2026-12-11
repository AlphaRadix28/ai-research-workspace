"""Phase 5 tests: multi-provider adapters, rate limiter, fallback chains, structured retry & summaries."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, AsyncIterator

import numpy as np
from pydantic import BaseModel, Field
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import ChainEntry, Settings, ThinkingLevel, load_settings  # noqa: E402
from app.schemas import WorkspaceError  # noqa: E402
from app.services.llm import (  # noqa: E402
    GeminiProviderAdapter,
    LLMMessage,
    LLMRouter,
    OpenAICompatProviderAdapter,
    PromptSections,
    ProviderCallError,
    RateLimiter,
    get_entry_context_budget,
    pacific_date_str,
    parse_retry_after,
    resolve_rate_bucket,
    trim_messages_to_budget,
)
from app.services.summaries import SourceSummaryPayload, generate_source_summary  # noqa: E402
from app.worker import claim_next_job, process_job  # noqa: E402


class _FakeUpdateResult:
    def __init__(self, modified_count: int) -> None:
        self.modified_count = modified_count


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        if length is None:
            return [deepcopy(d) for d in self._docs]
        return [deepcopy(d) for d in self._docs[:length]]


class _FakeCollection:
    def __init__(self, unique_keys: list[tuple[str, ...]] | None = None) -> None:
        self.docs: list[dict[str, Any]] = []
        self.unique_keys = unique_keys or []

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for key, cond in filt.items():
            if key == "$or":
                if not any(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif isinstance(cond, dict):
                if "$lt" in cond:
                    val = doc.get(key)
                    if val is None or not (val < cond["$lt"]):
                        return False
            elif doc.get(key) != cond:
                return False
        return True

    def find(self, filt: dict[str, Any]) -> _FakeCursor:
        return _FakeCursor([d for d in self.docs if self._matches(d, filt)])

    async def find_one(self, filt: dict[str, Any]) -> dict[str, Any] | None:
        for d in self.docs:
            if self._matches(d, filt):
                return deepcopy(d)
        return None

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(deepcopy(doc))

    async def count_documents(self, filt: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, filt))

    async def find_one_and_update(
        self,
        filt: dict[str, Any],
        update: dict[str, Any],
        sort: list[tuple[str, int]] | None = None,
        return_document: Any = None,
    ) -> dict[str, Any] | None:
        _ = return_document
        candidates = [d for d in self.docs if self._matches(d, filt)]
        if not candidates:
            return None
        if sort:
            field, direction = sort[0]
            candidates.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        target = candidates[0]
        if "$set" in update:
            target.update(deepcopy(update["$set"]))
        if "$inc" in update:
            for k, inc in update["$inc"].items():
                target[k] = int(target.get(k, 0)) + int(inc)
        return deepcopy(target)

    async def update_one(
        self, filt: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> _FakeUpdateResult:
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, inc in update["$inc"].items():
                        d[k] = int(d.get(k, 0)) + int(inc)
                if "$unset" in update:
                    for k in update["$unset"]:
                        d.pop(k, None)
                return _FakeUpdateResult(1)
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
            return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        _ = ordered
        for op in ops:
            await self.update_one(op._filter, op._doc, upsert=op._upsert)


class _FakeDB:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {
            "sources": _FakeCollection(),
            "jobs": _FakeCollection(),
            "chunks": _FakeCollection(unique_keys=[("source_id", "locator_key", "text_hash")]),
            "embedding_cache": _FakeCollection(unique_keys=[("text_hash", "model")]),
            "usage": _FakeCollection(unique_keys=[("model", "date")]),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection()
        return self._cols[name]


class _FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for idx, _ in enumerate(texts):
            vec = np.zeros(384, dtype=np.float32)
            vec[idx % 384] = 1.0
            out.append(vec)
        return out


class _ScriptedProvider:
    """Deterministic fake provider supporting scripted responses and streaming errors."""

    def __init__(self, configured: bool = True) -> None:
        self.configured = configured
        self.calls: list[dict[str, Any]] = []
        self.generate_handlers: dict[str, list[Any]] = {}
        self.stream_handlers: dict[str, list[Any]] = {}

    def is_configured(self, settings: Settings) -> bool:
        _ = settings
        return self.configured

    def queue_generate(self, model: str, outcome: Any) -> None:
        self.generate_handlers.setdefault(model, []).append(outcome)

    def queue_stream(self, model: str, outcome: Any) -> None:
        self.stream_handlers.setdefault(model, []).append(outcome)

    async def generate_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        response_model: type[BaseModel] | None = None,
        temperature: float | None = None,
    ) -> str:
        _ = (settings, temperature)
        self.calls.append(
            {
                "kind": "generate",
                "model": model,
                "messages": messages,
                "thinking_level": thinking_level,
                "response_model": response_model,
            }
        )
        queue = self.generate_handlers.get(model, [])
        outcome = queue.pop(0) if queue else "ok"
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            res = outcome(messages, thinking_level, response_model)
            if isinstance(res, Exception):
                raise res
            return str(res)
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
        _ = (settings, temperature)
        self.calls.append(
            {
                "kind": "stream",
                "model": model,
                "messages": messages,
                "thinking_level": thinking_level,
            }
        )
        queue = self.stream_handlers.get(model, [])
        outcome = queue.pop(0) if queue else ["ok"]
        if isinstance(outcome, Exception):
            raise outcome
        for item in outcome:
            if isinstance(item, Exception):
                raise item
            yield str(item)


class _ToySchema(BaseModel):
    answer: str = Field(min_length=1)
    confidence: int = Field(ge=1, le=5)


def test_provider_adapters_sdk_config_and_openai_compat_payloads() -> None:
    """Gemini maps ThinkingLevel + response_schema cleanly; NVIDIA/Groq omit thinking_level."""
    gemini = GeminiProviderAdapter()
    cfg = gemini._build_config(
        system_instruction="Be concise",
        thinking_level="high",
        response_model=_ToySchema,
        temperature=0.1,
    )
    assert cfg.system_instruction == "Be concise"
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_schema is _ToySchema
    assert str(cfg.thinking_config.thinking_level).endswith("HIGH")

    with pytest.raises(ValueError, match="minimal"):
        gemini._build_config(
            system_instruction=None,
            thinking_level="minimal",  # type: ignore[arg-type]
            response_model=None,
            temperature=None,
        )

    groq_adapter = OpenAICompatProviderAdapter("groq")
    payload = groq_adapter._payload_messages(
        [LLMMessage(role="user", content="Explain attention")],
        _ToySchema,
    )
    assert payload[0]["role"] == "system"
    assert '"confidence"' in payload[0]["content"]
    assert payload[1]["content"] == "Explain attention"
    assert parse_retry_after("17") == 17


def test_rate_limiter_rpm_queue_wait_shared_nvidia_and_pacific_rpd() -> None:
    """RPM queues within LLM_QUEUE_WAIT_SEC, NVIDIA models share NVIDIA_RPM, and RPD resets at midnight PT."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "NVIDIA_RPM": "2",
            "LLM_QUEUE_WAIT_SEC": "10",
            "MODEL_LIMITS": "gemini-4-hydrogen:1/1000/2,nvidia/explicit:5/0/0",
        },
    )
    # NVIDIA models absent from MODEL_LIMITS share nvidia:__shared__
    b1, l1 = resolve_rate_bucket(settings, ChainEntry(provider="nvidia", model="meta/llama-3.3-70b"))
    b2, l2 = resolve_rate_bucket(settings, ChainEntry(provider="nvidia", model="qwen/qwen3-235b"))
    assert b1 == b2 == "nvidia:__shared__"
    assert l1.rpm == l2.rpm == 2

    b3, l3 = resolve_rate_bucket(settings, ChainEntry(provider="nvidia", model="nvidia/explicit"))
    assert b3 == "nvidia/explicit" and l3.rpm == 5

    async def _run() -> None:
        db = _FakeDB()
        now_mono = [1000.0]
        slept: list[float] = []
        # 2026-12-11T07:59:59Z == 2026-12-10T23:59:59-08:00 in Los Angeles
        now_dt = [datetime(2026, 12, 11, 7, 59, 59, tzinfo=timezone.utc)]

        async def _fake_sleep(sec: float) -> None:
            slept.append(sec)
            now_mono[0] += sec

        limiter = RateLimiter(
            settings=settings,
            db=db,
            now_monotonic=lambda: now_mono[0],
            now_utc=lambda: now_dt[0],
            sleep_fn=_fake_sleep,
        )
        g_entry = ChainEntry(provider="gemini", model="gemini-4-hydrogen")

        # 1st call succeeds cleanly
        ok1, _, _ = await limiter.acquire(g_entry, est_tokens=100)
        assert ok1 is True

        # Advance 55s -> 5s left until 60s window opens (<= LLM_QUEUE_WAIT_SEC=10) -> queues & succeeds
        now_mono[0] += 55.0
        ok2, _, _ = await limiter.acquire(g_entry, est_tokens=100)
        assert ok2 is True
        assert len(slept) == 1 and slept[0] == pytest.approx(5.0)

        # Immediately try 3rd call (daily RPD=2 reached) -> rejected
        ok3, reason3, _ = await limiter.acquire(g_entry, est_tokens=100)
        assert ok3 is False
        assert "RPD" in (reason3 or "")

        # Cross midnight Pacific (08:00:00Z = 00:00:00 PST on 2026-12-11) -> RPD resets!
        now_dt[0] = datetime(2026, 12, 11, 8, 0, 0, tzinfo=timezone.utc)
        now_mono[0] += 61.0
        assert pacific_date_str(now_dt[0]) == "2026-12-11"

        # Oversized single prompt (> TPM=1000) must skip immediately without sleeping
        ok_over, reason_over, _ = await limiter.acquire(g_entry, est_tokens=1500)
        assert ok_over is False
        assert "TPM" in (reason_over or "")

        ok4, _, _ = await limiter.acquire(g_entry, est_tokens=100)
        assert ok4 is True

        # Check persisted usage docs have both dates
        docs = {d["date"]: d["count"] for d in db["usage"].docs}
        assert docs == {"2026-12-10": 2, "2026-12-11": 1}

    asyncio.run(_run())


def test_fallback_on_429_5xx_404_cooldown_skip_and_no_midstream_fallback() -> None:
    """429/5xx/404 fall back pre-token and cooldown-skip subsequent requests; post-token stream errors abort."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "GEMINI_API_KEY": "g-key",
            "NVIDIA_API_KEY": "n-key",
            "GROQ_API_KEY": "q-key",
            "CHAIN_RESEARCH": "nvidia:m-nvidia,gemini:gemini-4-hydrogen,groq:openai/gpt-oss-120b",
            "COOLDOWN_SEC": "120",
        },
    )

    async def _run() -> None:
        db = _FakeDB()
        now_mono = [500.0]
        limiter = RateLimiter(settings=settings, db=db, now_monotonic=lambda: now_mono[0])
        nvidia_p = _ScriptedProvider()
        gemini_p = _ScriptedProvider()
        groq_p = _ScriptedProvider()
        router = LLMRouter(
            settings=settings,
            db=db,
            rate_limiter=limiter,
            providers={"nvidia": nvidia_p, "gemini": gemini_p, "groq": groq_p},
            backoff_sec=0.0,
        )

        # 1) NVIDIA 429 (retry-after=150), Gemini 404, Groq succeeds
        nvidia_p.queue_generate("m-nvidia", ProviderCallError(429, "rate limited", retry_after=150))
        gemini_p.queue_generate("gemini-4-hydrogen", ProviderCallError(404, "model missing"))
        groq_p.queue_generate("openai/gpt-oss-120b", "final-groq-answer")

        res = await router.generate_text([LLMMessage(role="user", content="Hi")], mode="research")
        assert res.text == "final-groq-answer"
        assert res.provider == "groq"
        assert res.attempts == 3
        # thinking_level never passed to Groq
        assert groq_p.calls[-1]["thinking_level"] is None

        # 2) Subsequent call at t+10s skips BOTH nvidia and gemini without invoking them
        now_mono[0] += 10.0
        groq_p.queue_generate("openai/gpt-oss-120b", "second-groq")
        res2 = await router.generate_text([LLMMessage(role="user", content="Hi2")], mode="research")
        assert res2.text == "second-groq"
        assert len(nvidia_p.calls) == 1
        assert len(gemini_p.calls) == 1

        # 3) Advance t+130s (total 140s): gemini cooldown (120s) expired, nvidia retry-after (150s) active
        now_mono[0] += 130.0
        gemini_p.queue_generate("gemini-4-hydrogen", "gemini-recovered")
        res3 = await router.generate_text([LLMMessage(role="user", content="Hi3")], mode="research")
        assert res3.text == "gemini-recovered"
        assert gemini_p.calls[-1]["thinking_level"] == "high"
        assert len(nvidia_p.calls) == 1  # Still skipped due to 150s retry-after

        # 4) All providers failing raises WorkspaceError(429, rate_limited)
        now_mono[0] += 30.0
        nvidia_p.queue_generate("m-nvidia", ProviderCallError(503, "down"))
        gemini_p.queue_generate("gemini-4-hydrogen", ProviderCallError(429, "quota", retry_after=45))
        groq_p.queue_generate("openai/gpt-oss-120b", ProviderCallError(504, "timeout"))
        with pytest.raises(WorkspaceError) as exc_info:
            await router.generate_text([LLMMessage(role="user", content="Fail")], mode="research")
        assert exc_info.value.status_code == 429
        assert exc_info.value.code == "rate_limited"
        assert exc_info.value.retry_after == 45

        # 5) Streaming: pre-token 503 falls back; post-token 503 raises immediately
        now_mono[0] += 300.0
        nvidia_p.queue_stream("m-nvidia", [ProviderCallError(503, "upstream down before token")])
        gemini_p.queue_stream("gemini-4-hydrogen", ["Hello ", "world"])
        events = [
            ev
            async for ev in router.stream_text(
                [LLMMessage(role="user", content="Stream")], mode="research"
            )
        ]
        tokens = "".join(ev.text for ev in events if ev.type == "token")
        assert tokens == "Hello world"
        assert events[0].provider == "gemini"

        nvidia_p.calls.clear()
        gemini_p.calls.clear()
        groq_p.calls.clear()
        now_mono[0] += 300.0
        nvidia_p.queue_stream(
            "m-nvidia",
            ["partial-", ProviderCallError(503, "mid-stream reset")],
        )
        with pytest.raises(ProviderCallError, match="mid-stream reset"):
            _ = [
                ev
                async for ev in router.stream_text(
                    [LLMMessage(role="user", content="MidFail")], mode="research"
                )
            ]
        # Did not fall back to Gemini or Groq after first token
        assert len(gemini_p.calls) == 0
        assert len(groq_p.calls) == 0

    asyncio.run(_run())


def test_context_budget_groq_exclusion_and_structured_json_retry() -> None:
    """Studio drops Groq; Groq caps input to GROQ_MAX_INPUT_TOKENS; bad JSON gets 1 corrective retry."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "GEMINI_API_KEY": "g-key",
            "GROQ_API_KEY": "q-key",
            "NVIDIA_API_KEY": "n-key",
            "CHAIN_STUDIO": "nvidia:n-smart,groq:openai/gpt-oss-120b,gemini:gemini-4-hydrogen",
            "CHAIN_FAST": "nvidia:n-fast,groq:openai/gpt-oss-120b,gemini:gemini-3.5-flash-lite",
            "GROQ_MAX_INPUT_TOKENS": "200",
        },
    )
    groq_entry = ChainEntry(provider="groq", model="openai/gpt-oss-120b")
    assert get_entry_context_budget(settings, groq_entry, mode="fast") == 200

    # Context trimming drops trailing context blocks while preserving question
    huge_blocks = [f"Block {i}: " + ("word " * 80) for i in range(6)]
    trimmed = trim_messages_to_budget(
        PromptSections(
            system_prompt="System rules.",
            context_blocks=huge_blocks,
            user_prompt="Core question?",
        ),
        max_input_tokens=400,
    )
    assert "Core question?" in trimmed[-1].content
    assert len(trimmed[-1].content) <= 1700

    async def _run() -> None:
        db = _FakeDB()
        nvidia_p = _ScriptedProvider()
        gemini_p = _ScriptedProvider()
        groq_p = _ScriptedProvider()
        router = LLMRouter(
            settings=settings,
            db=db,
            providers={"nvidia": nvidia_p, "gemini": gemini_p, "groq": groq_p},
            backoff_sec=0.0,
        )

        # Studio chain must exclude groq completely even if nvidia fails
        studio_entries, _ = router.select_chain("studio")
        assert all(e.provider != "groq" for e in studio_entries)

        # Structured output: first call on nvidia returns broken JSON, retry fixes it -> same model succeeds
        nvidia_p.queue_generate("n-fast", "not json at all")
        nvidia_p.queue_generate("n-fast", '```json\n{"answer":"Fixed","confidence":5}\n```')
        parsed, meta = await router.generate_structured(
            [LLMMessage(role="user", content="Give structured")],
            response_model=_ToySchema,
            mode="fast",
        )
        assert parsed.answer == "Fixed" and parsed.confidence == 5
        assert meta.provider == "nvidia"
        assert len(nvidia_p.calls) == 2

        # If BOTH attempt and retry fail validation on nvidia, falls back to groq
        nvidia_p.queue_generate("n-fast", '{"bad":1}')
        nvidia_p.queue_generate("n-fast", '{"still_bad":2}')
        groq_p.queue_generate("openai/gpt-oss-120b", '{"answer":"From Groq","confidence":4}')
        parsed2, meta2 = await router.generate_structured(
            [LLMMessage(role="user", content="Fallback structured")],
            response_model=_ToySchema,
            mode="fast",
        )
        assert parsed2.answer == "From Groq"
        assert meta2.provider == "groq"

    asyncio.run(_run())


def test_worker_generates_source_summary_without_blocking_ready_on_failure() -> None:
    """Worker populates summary + key_topics via CHAIN_FAST, and keeps ready if LLM fails."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={
            "GEMINI_API_KEY": "g-key",
            "CHAIN_FAST": "gemini:gemini-3.5-flash-lite",
        },
    )

    async def _noop_probe(db: Any, source_id: str, probe_vec: Any, timeout: int) -> tuple[bool, None]:
        _ = (db, source_id, probe_vec, timeout)
        return True, None

    async def _run() -> None:
        db = _FakeDB()
        embedder = _FakeEmbedder()

        # 1) Happy path: summary + key_topics saved onto ready source
        await db["sources"].insert_one(
            {
                "_id": "src-sum-1",
                "notebook_id": "nb-1",
                "type": "text",
                "title": "Transformer Notes",
                "raw_text": "Self-attention weights token relationships across sequences efficiently.",
                "status": "queued",
                "total_pages": 0,
                "processed_pages": 0,
                "last_processed_page": 0,
                "summary": "",
                "key_topics": [],
            }
        )
        await db["jobs"].insert_one(
            {
                "_id": "job-sum-1",
                "source_id": "src-sum-1",
                "state": "queued",
                "lease_until": None,
                "attempts": 0,
            }
        )
        gemini_ok = _ScriptedProvider()
        gemini_ok.queue_generate(
            "gemini-3.5-flash-lite",
            '{"summary":"Covers scaled dot-product self-attention.","key_topics":["Self-Attention","Transformers"]}',
        )
        router_ok = LLMRouter(
            settings=settings,
            db=db,
            providers={"gemini": gemini_ok},
            backoff_sec=0.0,
        )

        job1 = await claim_next_job(db)
        assert job1 is not None
        await process_job(
            job1,
            db=db,
            settings=settings,
            embedder=embedder,  # type: ignore[arg-type]
            probe_fn=_noop_probe,
            llm_router=router_ok,
        )
        src1 = await db["sources"].find_one({"_id": "src-sum-1"})
        assert src1 is not None and src1["status"] == "ready"
        assert src1["summary"] == "Covers scaled dot-product self-attention."
        assert src1["key_topics"] == ["Self-Attention", "Transformers"]

        # 2) Failing LLM path: summary fails 429, source MUST still be ready & job done
        await db["sources"].insert_one(
            {
                "_id": "src-sum-2",
                "notebook_id": "nb-1",
                "type": "text",
                "title": "Resilient Doc",
                "raw_text": "Retrieval-augmented generation reduces hallucinations.",
                "status": "queued",
                "total_pages": 0,
                "processed_pages": 0,
                "last_processed_page": 0,
                "summary": "",
                "key_topics": [],
            }
        )
        await db["jobs"].insert_one(
            {
                "_id": "job-sum-2",
                "source_id": "src-sum-2",
                "state": "queued",
                "lease_until": None,
                "attempts": 0,
            }
        )
        gemini_fail = _ScriptedProvider()
        gemini_fail.queue_generate(
            "gemini-3.5-flash-lite",
            ProviderCallError(429, "quota exhausted"),
        )
        router_fail = LLMRouter(
            settings=settings,
            db=db,
            providers={"gemini": gemini_fail},
            backoff_sec=0.0,
        )
        job2 = await claim_next_job(db)
        assert job2 is not None
        await process_job(
            job2,
            db=db,
            settings=settings,
            embedder=embedder,  # type: ignore[arg-type]
            probe_fn=_noop_probe,
            llm_router=router_fail,
        )
        src2 = await db["sources"].find_one({"_id": "src-sum-2"})
        job2_after = await db["jobs"].find_one({"_id": "job-sum-2"})
        assert src2 is not None and src2["status"] == "ready"
        assert src2["summary"] == ""
        assert job2_after is not None and job2_after["state"] == "done"

        # Direct summary call with empty source skips cleanly
        assert (
            await generate_source_summary(
                source_id="nonexistent",
                title="Empty",
                db=db,
                settings=settings,
                llm_router=router_ok,
            )
            is False
        )

    asyncio.run(_run())
