"""Phase 3 tests: R2 multipart uploads, session size limits, SSRF, Jina cache, and source routes."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.notebooks import get_r2_delete_hook  # noqa: E402
from app.routes.uploads import get_r2_service  # noqa: E402
from app.schemas import WorkspaceError, utc_now  # noqa: E402
from app.services.url_fetcher import (  # noqa: E402
    fetch_url_via_jina,
    validate_public_http_url,
)


class _FakeUpdateResult:
    def __init__(self, modified_count: int) -> None:
        self.modified_count = modified_count


class _FakeDeleteResult:
    def __init__(self, deleted_count: int) -> None:
        self.deleted_count = deleted_count


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, field: str, direction: int) -> _FakeCursor:
        self._docs = sorted(
            self._docs, key=lambda d: d.get(field), reverse=(direction < 0)
        )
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
            if isinstance(cond, dict):
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
                if "$ne" in cond and doc.get(key) == cond["$ne"]:
                    return False
            elif doc.get(key) != cond:
                return False
        return True

    def find(
        self, filt: dict[str, Any], projection: dict[str, int] | None = None
    ) -> _FakeCursor:
        matched = [d for d in self.docs if self._matches(d, filt)]
        if projection:
            projected = []
            for d in matched:
                item = {k: v for k, v in d.items() if projection.get(k) or k == "_id"}
                projected.append(item)
            matched = projected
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
            new_doc = deepcopy(filt)
            if "$set" in update:
                new_doc.update(deepcopy(update["$set"]))
            self.docs.append(new_doc)
            return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)

    async def update_many(
        self, filt: dict[str, Any], update: dict[str, Any]
    ) -> _FakeUpdateResult:
        count = 0
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
                count += 1
        return _FakeUpdateResult(count)

    async def delete_one(self, filt: dict[str, Any]) -> _FakeDeleteResult:
        for idx, d in enumerate(self.docs):
            if self._matches(d, filt):
                self.docs.pop(idx)
                return _FakeDeleteResult(1)
        return _FakeDeleteResult(0)

    async def delete_many(self, filt: dict[str, Any]) -> _FakeDeleteResult:
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._matches(d, filt)]
        return _FakeDeleteResult(before - len(self.docs))


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection()
        return self._cols[name]


class _FakeR2Service:
    def __init__(self, actual_sizes: dict[str, int] | None = None) -> None:
        self.counter = 0
        self.created: list[tuple[str, str]] = []
        self.completed: list[tuple[str, str, list[dict[str, object]]]] = []
        self.aborted: list[tuple[str, str]] = []
        self.deleted_keys: list[str] = []
        self.actual_sizes = actual_sizes or {}

    async def create_multipart_upload(self, key: str) -> str:
        self.counter += 1
        uid = f"mp-{self.counter}"
        self.created.append((key, uid))
        return uid

    async def presign_upload_part(
        self, key: str, upload_id: str, part_number: int, expires_in: int = 3600
    ) -> str:
        return f"https://r2.example.test/{key}?uploadId={upload_id}&partNumber={part_number}"

    async def complete_multipart_upload(
        self, key: str, upload_id: str, parts: list[dict[str, object]]
    ) -> None:
        self.completed.append((key, upload_id, parts))

    async def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        self.aborted.append((key, upload_id))

    async def head_object_size(self, key: str) -> int:
        return self.actual_sizes.get(key, 1024)

    async def delete_objects(self, keys: list[str]) -> None:
        self.deleted_keys.extend(keys)


def _setup_test_app(
    tmp_path: Path,
    session_max_bytes: int = 100_000_000,
    upload_part_mb: int = 16,
    fake_r2: _FakeR2Service | None = None,
) -> tuple[TestClient, _FakeDatabase, _FakeR2Service, str]:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "APP_TOKEN=test-token",
                f"SESSION_MAX_BYTES={session_max_bytes}",
                f"UPLOAD_PART_MB={upload_part_mb}",
                "JINA_BASE_URL=https://r.jina.ai",
                "JINA_API_KEY=jina-secret",
            ]
        ),
        encoding="utf-8",
    )
    settings = load_settings(env_file=env_file, environ={})
    app = create_app(settings)
    fake_db = _FakeDatabase()
    r2 = fake_r2 or _FakeR2Service()

    async def _delete_hook(keys: list[str]) -> None:
        await r2.delete_objects(keys)

    app.dependency_overrides[verify_app_token] = lambda: "test-user"
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[get_r2_service] = lambda: r2
    app.dependency_overrides[get_r2_delete_hook] = lambda: _delete_hook

    client = TestClient(app)
    nb = client.post("/notebooks", json={"title": "Phase 3 Notebook"}).json()
    return client, fake_db, r2, nb["id"]


def test_multipart_upload_init_complete_and_abort_flow(tmp_path: Path) -> None:
    part_mb = 5
    part_bytes = part_mb * 1024 * 1024
    file_size = part_bytes * 2 + 123  # requires 3 parts

    fake_r2 = _FakeR2Service()
    client, fake_db, r2, nb_id = _setup_test_app(
        tmp_path,
        session_max_bytes=50 * 1024 * 1024,
        upload_part_mb=part_mb,
        fake_r2=fake_r2,
    )

    init_resp = client.post(
        f"/notebooks/{nb_id}/uploads/init",
        json={
            "session_id": "sess-1",
            "files": [
                {"filename": "../evil/report.pdf", "bytes": file_size, "source_type": "pdf"}
            ],
        },
    )
    assert init_resp.status_code == 200
    body = init_resp.json()
    assert len(body["uploads"]) == 1
    up = body["uploads"][0]
    assert len(up["parts"]) == 3
    assert ".." not in up["r2_key"]
    assert up["r2_key"].endswith("report.pdf")

    # Configure fake HeadObject size to match uploaded file
    r2.actual_sizes[up["r2_key"]] = file_size

    complete_resp = client.post(
        f"/uploads/{up['upload_id']}/complete",
        json={
            "parts": [
                {"part_number": 2, "etag": '"etag2"'},
                {"part_number": 1, "etag": '"etag1"'},
                {"part_number": 3, "etag": '"etag3"'},
            ]
        },
    )
    assert complete_resp.status_code == 200
    c_body = complete_resp.json()
    assert c_body["status"] == "queued"
    assert c_body["bytes"] == file_size

    sources = client.get(f"/notebooks/{nb_id}/sources").json()["sources"]
    assert len(sources) == 1
    assert sources[0]["id"] == c_body["source_id"]
    assert sources[0]["type"] == "pdf"
    assert len(fake_db["jobs"].docs) == 1

    # Cannot abort an already completed upload
    abort_done = client.post(f"/uploads/{up['upload_id']}/abort")
    assert abort_done.status_code == 400

    # Initialize a second file and abort it cleanly
    init2 = client.post(
        f"/notebooks/{nb_id}/uploads/init",
        json={
            "session_id": "sess-2",
            "files": [{"filename": "notes.docx", "bytes": 4096, "source_type": "docx"}],
        },
    ).json()
    up2_id = init2["uploads"][0]["upload_id"]
    abort_ok = client.post(f"/uploads/{up2_id}/abort")
    assert abort_ok.status_code == 200
    assert len(r2.aborted) == 1


def test_session_max_bytes_enforced_at_init_and_complete(tmp_path: Path) -> None:
    fake_r2 = _FakeR2Service()
    client, fake_db, r2, nb_id = _setup_test_app(
        tmp_path,
        session_max_bytes=10_000,
        upload_part_mb=5,
        fake_r2=fake_r2,
    )

    # Reject oversized init immediately
    too_big = client.post(
        f"/notebooks/{nb_id}/uploads/init",
        json={
            "session_id": "sess-big",
            "files": [{"filename": "huge.pdf", "bytes": 10_001, "source_type": "pdf"}],
        },
    )
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "too_large"

    # Spoof small declared size at init, but R2 HeadObject reveals actual > SESSION_MAX_BYTES
    ok_init = client.post(
        f"/notebooks/{nb_id}/uploads/init",
        json={
            "session_id": "sess-spoof",
            "files": [{"filename": "spoof.pdf", "bytes": 5_000, "source_type": "pdf"}],
        },
    ).json()
    up = ok_init["uploads"][0]
    r2.actual_sizes[up["r2_key"]] = 15_000

    complete_spoof = client.post(
        f"/uploads/{up['upload_id']}/complete",
        json={"parts": [{"part_number": 1, "etag": '"e1"'}]},
    )
    assert complete_spoof.status_code == 413
    assert complete_spoof.json()["code"] == "too_large"
    assert up["r2_key"] in r2.deleted_keys
    assert fake_db["sources"].docs == []


def test_ssrf_blocks_private_and_loopback_ips() -> None:
    async def public_dns(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async def private_dns(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34", "10.0.0.12"]

    async def run() -> None:
        bad_urls = [
            "file:///etc/passwd",
            "ftp://example.com/a",
            "http://localhost:8000/health",
            "http://127.0.0.1/secret",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "https://user:pass@example.com/",
        ]
        for bad in bad_urls:
            with pytest.raises(WorkspaceError):
                await validate_public_http_url(bad, resolver=public_dns)

        with pytest.raises(WorkspaceError, match="restricted IP"):
            await validate_public_http_url("https://rebind.example.com", resolver=private_dns)

        safe = await validate_public_http_url(
            "https://example.com/paper", resolver=public_dns
        )
        assert safe == "https://example.com/paper"

    asyncio.run(run())


def test_jina_fetch_uses_24h_url_cache(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "JINA_BASE_URL=https://r.jina.ai\nJINA_API_KEY=jkey\nURL_CACHE_TTL_HOURS=24\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file=env_file, environ={})
    fake_db = _FakeDatabase()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["Authorization"] == "Bearer jkey"
        assert str(request.url) == "https://r.jina.ai/https://example.com/article"
        return httpx.Response(200, text="# Cached Article Title\n\nBody markdown text.")

    async def public_dns(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async def run() -> None:
        t1, m1 = await fetch_url_via_jina(
            "https://example.com/article",
            db=fake_db,
            settings=settings,
            resolver=public_dns,
            transport=httpx.MockTransport(handler),
        )
        assert t1 == "Cached Article Title"
        assert "Body markdown text." in m1
        assert calls == 1

        # Second call hits url_cache without triggering HTTP request
        t2, m2 = await fetch_url_via_jina(
            "https://example.com/article",
            db=fake_db,
            settings=settings,
            resolver=public_dns,
            transport=httpx.MockTransport(handler),
        )
        assert (t2, m2) == (t1, m1)
        assert calls == 1

        # Naive UTC datetime from driver still compares cleanly without TypeError
        fake_db["url_cache"].docs[0]["expires_at"] = (
            utc_now() + timedelta(hours=1)
        ).replace(tzinfo=None)
        t3, _ = await fetch_url_via_jina(
            "https://example.com/article",
            db=fake_db,
            settings=settings,
            resolver=public_dns,
            transport=httpx.MockTransport(handler),
        )
        assert t3 == t1
        assert calls == 1

        # Expired entry triggers fresh fetch
        fake_db["url_cache"].docs[0]["expires_at"] = utc_now() - timedelta(hours=1)
        await fetch_url_via_jina(
            "https://example.com/article",
            db=fake_db,
            settings=settings,
            resolver=public_dns,
            transport=httpx.MockTransport(handler),
        )
        assert calls == 2

    asyncio.run(run())


def test_direct_source_create_retry_and_delete_cascade(tmp_path: Path) -> None:
    fake_r2 = _FakeR2Service()
    client, fake_db, r2, nb_id = _setup_test_app(tmp_path, fake_r2=fake_r2)

    # Repo and youtube locked until Phase 10
    r_repo = client.post(
        f"/notebooks/{nb_id}/sources",
        json={"type": "repo", "url": "https://github.com/org/repo"},
    )
    assert r_repo.status_code == 400

    # Create note source
    created = client.post(
        f"/notebooks/{nb_id}/sources",
        json={"type": "note", "title": "Study Note", "content": "Important notes here."},
    )
    assert created.status_code == 201
    src = created.json()
    assert src["status"] == "queued"
    assert src["type"] == "note"

    # Simulate failed ingestion, then retry
    async def mark_error() -> None:
        await fake_db["sources"].update_one(
            {"_id": src["id"]}, {"$set": {"status": "error", "error": "Worker crash"}}
        )
        await fake_db["jobs"].update_many(
            {"source_id": src["id"]}, {"$set": {"state": "failed"}}
        )
        await fake_db["sources"].update_one(
            {"_id": src["id"]}, {"$set": {"r2_key": "notebooks/nb/doc.pdf"}}
        )
        await fake_db["chunks"].insert_one({"_id": "ch-1", "source_id": src["id"]})

    asyncio.run(mark_error())

    retried = client.post(f"/sources/{src['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"
    assert retried.json()["error"] is None
    assert fake_db["jobs"].docs[0]["state"] == "queued"

    # Delete source clears chunks, jobs, and R2 object
    deleted = client.delete(f"/sources/{src['id']}")
    assert deleted.status_code == 200
    assert fake_db["sources"].docs == []
    assert fake_db["chunks"].docs == []
    assert fake_db["jobs"].docs == []
    assert "notebooks/nb/doc.pdf" in r2.deleted_keys
