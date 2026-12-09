"""Phase 1 verification tests: config expansion, lazy validation, /health, list_models."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import load_settings, parse_chain, parse_model_limits  # noqa: E402
from app.main import create_app  # noqa: E402
from app.worker import run_idle_worker  # noqa: E402
from scripts.list_models import fetch_nvidia_models  # noqa: E402


def test_env_expansion_and_empty_nvidia_pruning(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "NVIDIA_SMART=",
                "NVIDIA_FAST=meta/llama-3.1-8b-instruct",
                "CHAIN_RESEARCH=nvidia:${NVIDIA_SMART},gemini:gemini-4-hydrogen",
                "CHAIN_FAST=gemini:gemini-3.5-flash-lite,nvidia:${NVIDIA_FAST}",
            ]
        ),
        encoding="utf-8",
    )
    settings = load_settings(env_file=env_file, environ={})

    assert [(e.provider, e.model) for e in settings.chain_research] == [
        ("gemini", "gemini-4-hydrogen")
    ]
    assert [(e.provider, e.model) for e in settings.chain_fast] == [
        ("gemini", "gemini-3.5-flash-lite"),
        ("nvidia", "meta/llama-3.1-8b-instruct"),
    ]


def test_model_limits_rsplit_supports_colons_in_model_id() -> None:
    parsed = parse_model_limits(
        "provider/model:free:12/64000/200,gemini-4-hydrogen:5/250000/20"
    )
    assert parsed["provider/model:free"].rpm == 12
    assert parsed["provider/model:free"].tpm == 64000
    assert parsed["provider/model:free"].rpd == 200
    assert parsed["gemini-4-hydrogen"].rpd == 20


def test_rejects_minimal_thinking_level(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("THINKING_LEVEL_STUDIO=minimal\n", encoding="utf-8")
    with pytest.raises(ValueError, match="minimal"):
        load_settings(env_file=env_file, environ={})


def test_parse_chain_rejects_unknown_provider() -> None:
    with pytest.raises(ValueError, match="Unsupported provider"):
        parse_chain("openai:gpt-5")


def test_lazy_validation_allows_health_without_mongo_or_r2(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FRONTEND_URL=http://localhost:5173\n", encoding="utf-8")
    settings = load_settings(env_file=env_file, environ={})

    with pytest.raises(RuntimeError, match="MONGODB_URI"):
        settings.require_mongo()
    with pytest.raises(RuntimeError, match="R2_ENDPOINT"):
        settings.require_r2()
    with pytest.raises(RuntimeError, match="APP_TOKEN"):
        settings.require_app_token()

    client = TestClient(create_app(settings))
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert isinstance(body["phase"], int) and body["phase"] >= 1
    assert "research" in body["chains"]


def test_fetch_nvidia_models_without_mongo_or_r2(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("NVIDIA_API_KEY=nvapi-test-key\n", encoding="utf-8")
    settings = load_settings(env_file=env_file, environ={})

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        assert request.headers["Authorization"] == "Bearer nvapi-test-key"
        return httpx.Response(
            200,
            content=json.dumps(
                {
                    "data": [
                        {"id": "z-org/model-b"},
                        {"id": "a-org/model-a"},
                        {"id": "a-org/model-a"},
                    ]
                }
            ),
        )

    models = fetch_nvidia_models(settings, transport=httpx.MockTransport(handler))
    assert models == ["a-org/model-a", "z-org/model-b"]


def test_idle_worker_runs_and_stops_cleanly() -> None:
    import asyncio

    async def _run() -> None:
        task = asyncio.create_task(run_idle_worker(poll_interval_sec=0.05))
        await asyncio.sleep(0.12)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())

