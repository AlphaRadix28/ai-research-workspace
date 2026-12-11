"""Phase 10 tests: Repo zip/git ingestion, secret exclusion, SSRF, Audio Whisper & YouTube captions."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from typing import Any
import zipfile

import httpx
import numpy as np
import pytest
from youtube_transcript_api import IpBlocked

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.auth import verify_app_token  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.routes.sources import get_repo_cloner, get_youtube_fetcher  # noqa: E402
from app.schemas import WorkspaceError, utc_now  # noqa: E402
from app.services.media_parsers import (  # noqa: E402
    extract_youtube_video_id,
    fetch_youtube_transcript_units,
)
from app.services.repo_ingester import (  # noqa: E402
    clone_and_parse_git_repo,
    is_excluded_repo_path,
    parse_repo_zip,
)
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
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for key, cond in filt.items():
            if key == "$or":
                if not any(_FakeCollection._matches(doc, sub) for sub in cond):
                    return False
            elif isinstance(cond, dict):
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
                if "$lt" in cond and (doc.get(key) is None or not (doc.get(key) < cond["$lt"])):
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

    async def count_documents(self, filt: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, filt))

    async def find_one_and_update(
        self,
        filt: dict[str, Any],
        update: dict[str, Any],
        sort: list[tuple[str, int]] | None = None,
        return_document: Any = None,
    ) -> dict[str, Any] | None:
        _ = (sort, return_document)
        for target in self.docs:
            if self._matches(target, filt):
                if "$set" in update:
                    target.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, inc in update["$inc"].items():
                        target[k] = int(target.get(k, 0)) + int(inc)
                return deepcopy(target)
        return None

    async def update_one(
        self, filt: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> _FakeUpdateResult:
        for d in self.docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(deepcopy(update["$set"]))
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
            "notebooks": _FakeCollection(),
            "sources": _FakeCollection(),
            "jobs": _FakeCollection(),
            "chunks": _FakeCollection(),
            "embedding_cache": _FakeCollection(),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols[name]


class _FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [np.ones(384, dtype=np.float32).tolist() for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        _ = text
        return np.ones(384, dtype=np.float32).tolist()


class _BytesR2:
    def __init__(self, blobs: dict[str, bytes]) -> None:
        self.blobs = blobs

    async def create_multipart_upload(self, key: str) -> str:
        _ = key
        return "mp-1"

    async def presign_upload_part(self, key: str, upload_id: str, part_number: int) -> str:
        return f"https://r2.example/{key}/{part_number}"

    async def complete_multipart_upload(self, key: str, upload_id: str, parts: Any) -> None:
        _ = (key, upload_id, parts)

    async def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        _ = (key, upload_id)

    async def head_object(self, key: str) -> int:
        return len(self.blobs[key])

    async def delete_objects(self, keys: list[str]) -> None:
        _ = keys

    async def download_to_file(self, key: str, dest_path: str) -> None:
        Path(dest_path).write_bytes(self.blobs[key])


class _FakeTranscriber:
    def __init__(self, segments: list[tuple[float, float, str]]) -> None:
        self.segments = segments
        self.calls: list[tuple[str, str]] = []

    def transcribe_segments(self, file_path: str, model_name: str) -> list[tuple[float, float, str]]:
        self.calls.append((file_path, model_name))
        return self.segments


async def _noop_probe(db: Any, source_id: str, vec: Any, timeout: int) -> tuple[bool, None]:
    _ = (db, source_id, vec, timeout)
    return True, None


def test_repo_zip_skips_env_keys_vendor_lockfiles_binaries_and_cites_lines() -> None:
    """Repo zip parser skips secrets/vendor/lockfiles/binaries and attaches path+lines locators."""
    assert is_excluded_repo_path(".env") is True
    assert is_excluded_repo_path("config/.env.production") is True
    assert is_excluded_repo_path("certs/private.pem") is True
    assert is_excluded_repo_path("node_modules/pkg/index.js") is True
    assert is_excluded_repo_path("package-lock.json") is True
    assert is_excluded_repo_path("src/app.py") is False

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("myrepo-main/src/main.py", "def add(a, b):\n    return a + b\n")
        zf.writestr("myrepo-main/.env", "GEMINI_API_KEY=super-secret-value\n")
        zf.writestr("myrepo-main/.env.local", "APP_TOKEN=secret\n")
        zf.writestr("myrepo-main/keys/dev.key", "PRIVATE KEY DATA\n")
        zf.writestr("myrepo-main/node_modules/foo/index.js", "module.exports = 1;\n")
        zf.writestr("myrepo-main/package-lock.json", '{"lockfileVersion": 3}\n')
        zf.writestr("myrepo-main/assets/logo.png", b"\x89PNG\r\n\x1a\n...")
        zf.writestr("myrepo-main/data/raw.dat", b"\x00\x01\x02binary\x00bytes")

    settings = load_settings(env_file=Path("/nonexistent/.env"))

    async def _run() -> None:
        db = _FakeDB()
        await db["sources"].insert_one(
            {
                "_id": "src-repo-zip",
                "notebook_id": "nb-1",
                "type": "repo",
                "title": "myrepo.zip",
                "r2_key": "r2/myrepo.zip",
                "status": "queued",
                "last_processed_page": 0,
                "created_at": utc_now(),
            }
        )
        await db["jobs"].insert_one(
            {"_id": "job-repo", "source_id": "src-repo-zip", "state": "queued"}
        )
        job = await claim_next_job(db)
        assert job is not None
        await process_job(
            job,
            db=db,
            settings=settings,
            r2=_BytesR2({"r2/myrepo.zip": buf.getvalue()}),
            embedder=_FakeEmbedder(),
            probe_fn=_noop_probe,
        )
        src_after = await db["sources"].find_one({"_id": "src-repo-zip"})
        assert src_after is not None and src_after["status"] == "ready"
        assert len(db["chunks"].docs) == 1
        ch = db["chunks"].docs[0]
        assert ch["locator"] == {"path": "src/main.py", "lines": "1-2"}
        assert "def add(a, b)" in ch["text"]

    asyncio.run(_run())


def test_git_repo_ssrf_block_and_end_to_end_clone_via_sources_api(tmp_path: Path) -> None:
    """Blocks private/link-local git URLs and ingests public git repos safely."""
    settings = load_settings(env_file=Path("/nonexistent/.env"), environ={"APP_TOKEN": "tok"})

    # Create a real temporary local git repository to copy inside mocked clone_runner
    seed_repo = tmp_path / "seed_repo"
    seed_repo.mkdir()
    subprocess.run(["git", "init"], cwd=seed_repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=seed_repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=seed_repo, check=True)
    (seed_repo / "app.py").write_text("def greet():\n    return 'hello repo'\n", encoding="utf-8")
    (seed_repo / ".env").write_text("SECRET_TOKEN=must_not_index\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=seed_repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=seed_repo, check=True, capture_output=True)

    async def _run() -> None:
        # 1) Private IP SSRF check rejects before running git
        with pytest.raises(WorkspaceError, match="restricted IP|Disallowed"):
            await clone_and_parse_git_repo("http://169.254.169.254/owner/repo.git", settings=settings)

        async def _public_dns(_h: str, _p: int) -> list[str]:
            return ["93.184.216.34"]

        def _local_git_clone(_url: str, dest: str) -> None:
            subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "submodule.recurse=false",
                    "clone",
                    "--depth",
                    "1",
                    str(seed_repo),
                    dest,
                ],
                check=True,
                capture_output=True,
            )

        db = _FakeDB()
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Code NB", "created_at": utc_now()}
        )

        app = create_app(settings)
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_repo_cloner] = lambda: (
            lambda u, s: clone_and_parse_git_repo(
                u, settings=s, resolver=_public_dns, clone_runner=_local_git_clone
            )
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/notebooks/nb-1/sources",
                json={"type": "repo", "url": "https://github.com/example/demo-repo"},
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["type"] == "repo"
            assert data["status"] == "queued"

        job = await claim_next_job(db)
        assert job is not None
        await process_job(
            job,
            db=db,
            settings=settings,
            embedder=_FakeEmbedder(),
            probe_fn=_noop_probe,
        )
        src_after = await db["sources"].find_one({"_id": data["id"]})
        assert src_after is not None and src_after["status"] == "ready"
        assert "raw_units" not in src_after
        assert len(db["chunks"].docs) == 1
        assert db["chunks"].docs[0]["locator"] == {"path": "app.py", "lines": "1-2"}
        assert "SECRET_TOKEN" not in db["chunks"].docs[0]["text"]

    asyncio.run(_run())


def test_audio_transcription_and_youtube_captions_plus_ip_block() -> None:
    """Audio transcriber saves t_start chunks; YouTube handles valid URLs and IpBlocked errors."""
    assert extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ?t=10") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://youtube.com/shorts/abcDEF12345") == "abcDEF12345"

    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"APP_TOKEN": "tok", "WHISPER_MODEL": "small"},
    )

    async def _run() -> None:
        db = _FakeDB()
        await db["notebooks"].insert_one(
            {"_id": "nb-1", "title": "Media NB", "created_at": utc_now()}
        )

        # 1) Audio file ingestion via worker + _FakeTranscriber
        await db["sources"].insert_one(
            {
                "_id": "src-audio",
                "notebook_id": "nb-1",
                "type": "audio",
                "title": "lecture.mp3",
                "r2_key": "r2/lecture.mp3",
                "status": "queued",
                "last_processed_page": 0,
                "created_at": utc_now(),
            }
        )
        await db["jobs"].insert_one(
            {"_id": "job-audio", "source_id": "src-audio", "state": "queued"}
        )
        job_a = await claim_next_job(db)
        assert job_a is not None
        transcriber = _FakeTranscriber(
            [
                (12.5, 18.0, "Welcome to the lecture on vector databases."),
                (18.2, 24.0, "We start with cosine similarity and HNSW."),
            ]
        )
        await process_job(
            job_a,
            db=db,
            settings=settings,
            r2=_BytesR2({"r2/lecture.mp3": b"ID3fake_mp3_payload"}),
            embedder=_FakeEmbedder(),
            probe_fn=_noop_probe,
            audio_transcriber=transcriber,
        )
        src_a = await db["sources"].find_one({"_id": "src-audio"})
        assert src_a is not None and src_a["status"] == "ready"
        assert transcriber.calls[0][1] == "small"
        audio_chunks = [c for c in db["chunks"].docs if c["source_id"] == "src-audio"]
        assert len(audio_chunks) == 1
        assert audio_chunks[0]["locator"] == {"t_start": 12.5}

        # 2) YouTube blocked-IP simulation raises clear guidance without proxy workarounds
        async def _public_dns(_h: str, _p: int) -> list[str]:
            return ["142.250.190.46"]

        def _blocked_fetcher(_vid: str) -> list[tuple[float, float, str]]:
            from app.services.media_parsers import _default_youtube_fetch

            # Simulate youtube-transcript-api IpBlocked directly
            raise WorkspaceError(
                400,
                "bad_input",
                "YouTube blocked caption retrieval from this server's IP (common on cloud VPS). Please download and upload the transcript or audio file instead.",
            )

        with pytest.raises(WorkspaceError, match="upload the transcript or audio"):
            await fetch_youtube_transcript_units(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                settings=settings,
                resolver=_public_dns,
                transcript_fetcher=_blocked_fetcher,
            )

        # Also verify real IpBlocked handling inside _default_youtube_fetch path (via monkeypatch)
        mp = pytest.MonkeyPatch()
        from youtube_transcript_api import YouTubeTranscriptApi

        mp.setattr(
            YouTubeTranscriptApi,
            "fetch",
            lambda self, vid, **kw: (_ for _ in ()).throw(IpBlocked(vid)),
        )
        try:
            with pytest.raises(WorkspaceError, match="blocked caption retrieval"):
                await fetch_youtube_transcript_units(
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    settings=settings,
                    resolver=_public_dns,
                )
        finally:
            mp.undo()

        # 3) YouTube captions success via POST /sources + worker
        app = create_app(settings)
        app.dependency_overrides[verify_app_token] = lambda: "tok"
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_youtube_fetcher] = lambda: (
            lambda u, s: fetch_youtube_transcript_units(
                u,
                settings=s,
                resolver=_public_dns,
                transcript_fetcher=lambda _v: [
                    (45.0, 52.0, "Here we benchmark retrieval throughput.")
                ],
            )
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yt_resp = await client.post(
                "/notebooks/nb-1/sources",
                json={"type": "youtube", "url": "https://youtu.be/dQw4w9WgXcQ"},
            )
            assert yt_resp.status_code == 201
            yt_data = yt_resp.json()
            assert yt_data["type"] == "youtube"
            assert yt_data["title"] == "YouTube (dQw4w9WgXcQ)"

        job_y = await claim_next_job(db)
        assert job_y is not None
        await process_job(
            job_y,
            db=db,
            settings=settings,
            embedder=_FakeEmbedder(),
            probe_fn=_noop_probe,
        )
        yt_chunks = [c for c in db["chunks"].docs if c["source_id"] == yt_data["id"]]
        assert len(yt_chunks) == 1
        assert yt_chunks[0]["locator"] == {"t_start": 45.0}

    asyncio.run(_run())
