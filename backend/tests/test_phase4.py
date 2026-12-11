"""Phase 4 tests: pypdfium2 streaming extraction, chunking, fastembed cache, lease & resume."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
from typing import Any

from bson.binary import Binary
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import load_settings  # noqa: E402
from app.schemas import utc_now  # noqa: E402
from app.services.embeddings import (  # noqa: E402
    embed_texts_with_cache,
    pack_vector,
    unpack_vector,
)
from app.services.ingest import (  # noqa: E402
    chunk_text,
    extract_pdf_page_batch,
    get_pdf_page_count,
    probe_vector_index,
    validate_pdf_magic_bytes,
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
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
                if "$lt" in cond:
                    val = doc.get(key)
                    if val is None or not (val < cond["$lt"]):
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
                if "$unset" in update:
                    for k in update["$unset"]:
                        d.pop(k, None)
                return _FakeUpdateResult(1)
        if upsert:
            new_doc = deepcopy(filt)
            if "$setOnInsert" in update:
                new_doc.update(deepcopy(update["$setOnInsert"]))
            if "$set" in update:
                new_doc.update(deepcopy(update["$set"]))
            self.docs.append(new_doc)
            return _FakeUpdateResult(1)
        return _FakeUpdateResult(0)

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        _ = ordered
        for op in ops:
            await self.update_one(op._filter, op._doc, upsert=True)


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {
            "chunks": _FakeCollection(unique_keys=[("source_id", "locator_key", "text_hash")])
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection()
        return self._cols[name]


class _FakeEmbedder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        out: list[list[float]] = []
        for idx, text in enumerate(texts):
            vec = [0.0] * 384
            vec[0] = float(len(text) % 97 + 1)
            vec[1] = float(idx + 1)
            out.append(vec)
        return out

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * 384
        vec[0] = float(len(text) % 97 + 1)
        return vec


def _build_minimal_pdf(pages_text: list[str]) -> bytes:
    """Create a valid multi-page PDF with embedded Helvetica text streams."""
    objects: list[bytes] = []
    # 1: Catalog, 2: Pages
    page_obj_nums: list[int] = []
    font_obj_num = 3 + len(pages_text) * 2
    for i in range(len(pages_text)):
        page_obj_nums.append(3 + i * 2)

    kids_ref = " ".join(f"{num} 0 R" for num in page_obj_nums)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(
        f"<< /Type /Pages /Kids [{kids_ref}] /Count {len(pages_text)} >>".encode("ascii")
    )

    for i, text in enumerate(pages_text):
        page_num = 3 + i * 2
        content_num = page_num + 1
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
        page_obj = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_obj_num} 0 R >> >> "
            f"/Contents {content_num} 0 R >>"
        ).encode("ascii")
        content_obj = (
            f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
            + stream_data
            + b"\nendstream"
        )
        objects.append(page_obj)
        objects.append(content_obj)

    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def test_chunk_text_respects_boundaries_and_overlap() -> None:
    text = " ".join(f"word{i}" for i in range(400))
    chunks = chunk_text(text, chunk_tokens=100, chunk_overlap=20)
    assert len(chunks) >= 3
    assert all(len(c) <= 450 for c in chunks)
    # Overlap carries trailing content into next chunk
    assert chunks[0].split()[-1] in chunks[1]


def test_pdf_extraction_and_magic_bytes_validation(tmp_path: Path) -> None:
    bad_file = tmp_path / "fake.pdf"
    bad_file.write_bytes(b"NOT_A_PDF_FILE")
    with pytest.raises(ValueError, match="%PDF-"):
        validate_pdf_magic_bytes(str(bad_file))

    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(
        _build_minimal_pdf(
            [
                "Alpha page one text",
                "Beta page two text",
                "Gamma page three text",
            ]
        )
    )
    validate_pdf_magic_bytes(str(pdf_path))
    assert asyncio.run(get_pdf_page_count(str(pdf_path))) == 3

    batch = asyncio.run(extract_pdf_page_batch(str(pdf_path), 2, 3))
    assert [p for p, _ in batch] == [2, 3]
    assert "Beta page two text" in batch[0][1]
    assert "Gamma page three text" in batch[1][1]


def test_embedding_cache_subbatching_and_binary_packing(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("EMBED_BATCH_SIZE=2\n", encoding="utf-8")
    settings = load_settings(env_file=env_file, environ={})
    db = _FakeDatabase()
    embedder = _FakeEmbedder()

    texts = ["alpha", "beta", "gamma", "alpha", "delta"]
    packed = asyncio.run(
        embed_texts_with_cache(texts, db=db, settings=settings, embedder=embedder)
    )
    assert len(packed) == len(texts)
    assert all(isinstance(v, Binary) for v in packed)
    # 4 unique strings split across EMBED_BATCH_SIZE=2 -> 2 batches
    assert [len(call) for call in embedder.calls] == [2, 2]

    arr = unpack_vector(packed[0])
    assert isinstance(arr, np.ndarray)
    assert arr.dtype == np.float32
    assert arr.shape == (384,)

    # Second call uses cache completely
    packed_again = asyncio.run(
        embed_texts_with_cache(["alpha", "delta"], db=db, settings=settings, embedder=embedder)
    )
    assert len(packed_again) == 2
    assert len(embedder.calls) == 2


def test_worker_kill_and_resume_with_checkpoints(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "INGEST_BATCH_PAGES=2",
                "EMBED_BATCH_SIZE=4",
                "CHUNK_TOKENS=400",
                "CHUNK_OVERLAP=50",
                "INDEX_PROBE_TIMEOUT_SEC=5",
            ]
        ),
        encoding="utf-8",
    )
    settings = load_settings(env_file=env_file, environ={})
    db = _FakeDatabase()
    embedder = _FakeEmbedder()

    pdf_bytes = _build_minimal_pdf(
        [
            "Page one operating systems kernel",
            "Page two virtual memory paging",
            "Page three file systems journaling",
            "Page four scheduling threads",
            "Page five concurrency locks",
        ]
    )

    class _FakeR2:
        def __init__(self) -> None:
            self.downloads = 0

        async def download_to_file(self, key: str, dest_path: str) -> None:
            _ = key
            self.downloads += 1
            Path(dest_path).write_bytes(pdf_bytes)

    class _CrashAfterBatch1Embedder(_FakeEmbedder):
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            if len(self.calls) >= 1:
                raise RuntimeError("Simulated SIGKILL during batch 2!")
            return super().embed_documents(texts)

    r2 = _FakeR2()
    now = utc_now()

    async def seed() -> None:
        await db["sources"].insert_one(
            {
                "_id": "src-pdf",
                "notebook_id": "nb-1",
                "type": "pdf",
                "title": "os_book.pdf",
                "r2_key": "notebooks/nb-1/uploads/u1/os_book.pdf",
                "status": "queued",
                "total_pages": 0,
                "processed_pages": 0,
                "last_processed_page": 0,
            }
        )
        await db["jobs"].insert_one(
            {
                "_id": "job-1",
                "source_id": "src-pdf",
                "state": "queued",
                "lease_until": None,
                "attempts": 0,
                "created_at": now,
            }
        )

    asyncio.run(seed())

    # Worker 1 claims job, completes pages 1-2, crashes on batch 2 (pages 3-4)
    job1 = asyncio.run(claim_next_job(db, lease_seconds=60))
    assert job1 is not None and job1["attempts"] == 1
    asyncio.run(
        process_job(job1, db=db, settings=settings, r2=r2, embedder=_CrashAfterBatch1Embedder())
    )

    src_mid = asyncio.run(db["sources"].find_one({"_id": "src-pdf"}))
    assert src_mid is not None
    assert src_mid["status"] == "error"
    assert src_mid["last_processed_page"] == 2
    assert len(db["chunks"].docs) == 2

    # Simulate stale/expired running lease (crash before error handler) and resume
    asyncio.run(
        db["jobs"].update_one(
            {"_id": "job-1"},
            {"$set": {"state": "running", "lease_until": now - timedelta(seconds=10)}},
        )
    )
    job2 = asyncio.run(claim_next_job(db, lease_seconds=60))
    assert job2 is not None and job2["attempts"] == 2

    probe_calls: list[str] = []

    async def fake_probe(
        _db: Any, source_id: str, _vec: Binary, _timeout: int
    ) -> tuple[bool, str | None]:
        probe_calls.append(source_id)
        return True, None

    asyncio.run(
        process_job(
            job2,
            db=db,
            settings=settings,
            r2=r2,
            embedder=embedder,
            probe_fn=fake_probe,
        )
    )

    src_done = asyncio.run(db["sources"].find_one({"_id": "src-pdf"}))
    job_done = asyncio.run(db["jobs"].find_one({"_id": "job-1"}))
    assert src_done is not None and job_done is not None
    assert src_done["status"] == "ready"
    assert src_done["last_processed_page"] == 5
    assert src_done["processed_pages"] == 5
    assert src_done["index_warning"] is None
    assert job_done["state"] == "done"
    assert probe_calls == ["src-pdf"]
    # Pages 1-2 kept, pages 3-5 added -> exact 5 unique page chunks, zero duplicates
    assert len(db["chunks"].docs) == 5
    pages_indexed = sorted(c["locator"]["page"] for c in db["chunks"].docs)
    assert pages_indexed == [1, 2, 3, 4, 5]


def test_zero_chunk_pdf_errors_without_polling_and_probe_timeout_warns(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("INDEX_PROBE_TIMEOUT_SEC=1\n", encoding="utf-8")
    settings = load_settings(env_file=env_file, environ={})
    db = _FakeDatabase()
    embedder = _FakeEmbedder()

    empty_pdf = _build_minimal_pdf([""])

    class _EmptyR2:
        async def download_to_file(self, _key: str, dest_path: str) -> None:
            Path(dest_path).write_bytes(empty_pdf)

    probe_called = False

    async def fail_if_called(*_args: Any) -> tuple[bool, str | None]:
        nonlocal probe_called
        probe_called = True
        return True, None

    async def run_zero_chunk() -> None:
        await db["sources"].insert_one(
            {
                "_id": "src-empty",
                "notebook_id": "nb-1",
                "type": "pdf",
                "title": "scanned.pdf",
                "r2_key": "notebooks/nb-1/scanned.pdf",
                "status": "queued",
                "last_processed_page": 0,
            }
        )
        await db["jobs"].insert_one(
            {"_id": "job-empty", "source_id": "src-empty", "state": "queued"}
        )
        job = await claim_next_job(db)
        assert job is not None
        await process_job(
            job,
            db=db,
            settings=settings,
            r2=_EmptyR2(),
            embedder=embedder,
            probe_fn=fail_if_called,
        )

    asyncio.run(run_zero_chunk())
    assert probe_called is False
    empty_src = asyncio.run(db["sources"].find_one({"_id": "src-empty"}))
    assert empty_src is not None
    assert empty_src["status"] == "error"
    assert "No extractable text" in empty_src["error"]

    # Inline note source + probe timeout -> ready with index_warning
    class _EmptyAggCursor:
        async def to_list(self, length: int = 1) -> list[dict[str, Any]]:
            _ = length
            return []

    async def empty_aggregate(_pipeline: list[dict[str, Any]]) -> _EmptyAggCursor:
        return _EmptyAggCursor()

    db["chunks"].aggregate = empty_aggregate  # type: ignore[attr-defined]

    async def run_inline_timeout() -> None:
        await db["sources"].insert_one(
            {
                "_id": "src-note",
                "notebook_id": "nb-1",
                "type": "note",
                "title": "My Note",
                "raw_text": "Direct inline research note content.",
                "status": "queued",
                "last_processed_page": 0,
            }
        )
        await db["jobs"].insert_one(
            {"_id": "job-note", "source_id": "src-note", "state": "queued"}
        )
        job = await claim_next_job(db)
        assert job is not None
        await process_job(
            job,
            db=db,
            settings=settings,
            embedder=embedder,
            probe_fn=lambda d, sid, v, _t: probe_vector_index(
                d, sid, v, timeout_sec=1, poll_interval_sec=0.05
            ),
        )

    asyncio.run(run_inline_timeout())
    note_src = asyncio.run(db["sources"].find_one({"_id": "src-note"}))
    assert note_src is not None
    assert note_src["status"] == "ready"
    assert "raw_text" not in note_src
    assert note_src["index_warning"] is not None
