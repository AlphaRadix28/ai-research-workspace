"""Phase 9 tests: real scanned-PDF OCR, DOCX, PPTX, EPUB fixtures & zip security hardening."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import stat
import sys
from typing import Any
import zipfile

import docx
import numpy as np
from PIL import Image, ImageDraw
from pptx import Presentation
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import load_settings  # noqa: E402
from app.schemas import PageRangeSpec, utc_now  # noqa: E402
from app.services.ingest import TesseractOcrEngine, extract_pdf_page_batch  # noqa: E402
from app.services.parsers import (  # noqa: E402
    extract_rich_document_units,
    parse_docx_sections,
    parse_epub_chapters,
    parse_pptx_slides,
)
from app.services.studio_context import build_studio_context  # noqa: E402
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
            "sources": _FakeCollection(),
            "jobs": _FakeCollection(),
            "chunks": _FakeCollection(),
            "embedding_cache": _FakeCollection(),
        }

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols[name]


class _FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for idx, _ in enumerate(texts):
            vec = np.zeros(384, dtype=np.float32)
            vec[idx % 384] = 1.0
            out.append(vec.tolist())
        return out

    def embed_query(self, text: str) -> list[float]:
        _ = text
        vec = np.zeros(384, dtype=np.float32)
        vec[0] = 1.0
        return vec.tolist()


class _FakeReranker:
    def rerank(self, query: str, documents: list[str]) -> list[float]:
        _ = query
        return [float(len(documents) - i) for i in range(len(documents))]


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


class _FakeOcrEngine:
    def __init__(self, returned_text: str) -> None:
        self.returned_text = returned_text
        self.calls: list[tuple[tuple[int, int], str]] = []

    def extract_text(self, image: Any, langs: str) -> str:
        self.calls.append((image.size, langs))
        return self.returned_text


async def _noop_probe(db: Any, source_id: str, vec: Any, timeout: int) -> tuple[bool, None]:
    _ = (db, source_id, vec, timeout)
    return True, None


def _make_scanned_pdf_bytes() -> bytes:
    """Create a real image-only 1-page PDF (no text layer) via PIL."""
    img = Image.new("RGB", (400, 120), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "SCANNED OCR FIXTURE", fill=(0, 0, 0))
    buf = BytesIO()
    img.save(buf, format="PDF")
    return buf.getvalue()


def _make_docx_bytes() -> bytes:
    doc = docx.Document()
    doc.add_heading("Chapter 1 Architecture", level=1)
    doc.add_paragraph("Overview of hybrid vector retrieval pipelines.")
    doc.add_heading("Chapter 2 Benchmarks", level=1)
    doc.add_paragraph("Latency improved 3x under cross-encoder reranking.")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Mode"
    table.rows[0].cells[1].text = "Latency"
    table.rows[1].cells[0].text = "Optimised"
    table.rows[1].cells[1].text = "42ms"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Slide One Overview"
    s1.placeholders[1].text = "Ingesting presentations slide by slide."

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Slide Two Results"
    s2.placeholders[1].text = "Precision reaches 94% on benchmark set."
    notes = s2.notes_slide.notes_text_frame
    notes.text = "Speaker reminder: emphasize local FastEmbed cost savings."
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _make_epub_bytes() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles><rootfile full-path=\"OEBPS/content.opf\" media-type=\"application/oebps-package+xml\"/></rootfiles>"
            "</container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            "<manifest>"
            '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            '<spine><itemref idref="c2"/><itemref idref="c1"/></spine>'
            "</package>",
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            "<html><head><style>body{color:red}</style><script>alert(1)</script></head>"
            "<body><h1>Second In Spine</h1><p>Later narrative content.</p></body></html>",
        )
        zf.writestr(
            "OEBPS/ch2.xhtml",
            "<html><body><h1>First In Spine</h1><p>Opening chapter text.</p></body></html>",
        )
    return buf.getvalue()


def test_scanned_pdf_triggers_ocr_at_dpi_and_worker_indexes_page(tmp_path: Path) -> None:
    """Scanned image-only PDF falls back to rendered DPI OCR and saves page-1 chunks."""
    pdf_path = tmp_path / "scanned.pdf"
    pdf_bytes = _make_scanned_pdf_bytes()
    pdf_path.write_bytes(pdf_bytes)

    ocr_stub = _FakeOcrEngine("Extracted scanned text via OCR fallback on page one.")

    async def _run() -> None:
        pages = await extract_pdf_page_batch(
            str(pdf_path),
            1,
            1,
            ocr_min_chars=50,
            ocr_dpi=200,
            ocr_langs="eng",
            ocr_engine=ocr_stub,
        )
        assert len(pages) == 1
        assert pages[0][0] == 1
        assert "OCR fallback" in pages[0][1]
        # Rendered bitmap reflects OCR_DPI scaling (> default 72dpi size 400x120)
        assert len(ocr_stub.calls) == 1
        assert ocr_stub.calls[0][1] == "eng"
        assert ocr_stub.calls[0][0][0] > 400

        # Real TesseractOcrEngine degrades gracefully if tesseract CLI isn't present
        real_engine = TesseractOcrEngine()
        res = real_engine.extract_text(Image.new("RGB", (10, 10), color="white"), "eng")
        assert isinstance(res, str)

        # End-to-end worker ingestion on scanned PDF marks ready with page=1 citation
        settings = load_settings(
            env_file=Path("/nonexistent/.env"),
            environ={"OCR_MIN_CHARS": "50", "OCR_DPI": "200", "OCR_LANGS": "eng"},
        )
        db = _FakeDB()
        await db["sources"].insert_one(
            {
                "_id": "src-scan",
                "notebook_id": "nb-1",
                "type": "pdf",
                "title": "scanned.pdf",
                "r2_key": "r2/scanned.pdf",
                "status": "queued",
                "last_processed_page": 0,
                "created_at": utc_now(),
            }
        )
        await db["jobs"].insert_one(
            {"_id": "job-scan", "source_id": "src-scan", "state": "queued"}
        )
        job = await claim_next_job(db)
        assert job is not None
        await process_job(
            job,
            db=db,
            settings=settings,
            r2=_BytesR2({"r2/scanned.pdf": pdf_bytes}),
            embedder=_FakeEmbedder(),
            probe_fn=_noop_probe,
            ocr_engine=_FakeOcrEngine("Recovered scanned OCR ledger contents."),
        )
        src_after = await db["sources"].find_one({"_id": "src-scan"})
        assert src_after is not None and src_after["status"] == "ready"
        assert db["chunks"].docs[0]["locator"] == {"page": 1}

    asyncio.run(_run())


def test_real_docx_pptx_epub_fixtures_and_page_ranges_scoping() -> None:
    """Ingests real DOCX, PPTX (+speaker notes), and EPUB fixtures with accurate locators & ranges."""
    settings = load_settings(
        env_file=Path("/nonexistent/.env"),
        environ={"MAX_UNZIPPED_BYTES": "10485760"},
    )
    r2 = _BytesR2(
        {
            "r2/doc.docx": _make_docx_bytes(),
            "r2/deck.pptx": _make_pptx_bytes(),
            "r2/book.epub": _make_epub_bytes(),
        }
    )

    async def _run() -> None:
        db = _FakeDB()
        for idx, (sid, stype, title, key) in enumerate(
            [
                ("src-docx", "docx", "Design.docx", "r2/doc.docx"),
                ("src-pptx", "pptx", "Deck.pptx", "r2/deck.pptx"),
                ("src-epub", "epub", "Guide.epub", "r2/book.epub"),
            ],
            start=1,
        ):
            await db["sources"].insert_one(
                {
                    "_id": sid,
                    "notebook_id": "nb-1",
                    "type": stype,
                    "title": title,
                    "r2_key": key,
                    "status": "queued",
                    "last_processed_page": 0,
                    "created_at": utc_now(),
                }
            )
            await db["jobs"].insert_one({"_id": f"j-{idx}", "source_id": sid, "state": "queued"})
            job = await claim_next_job(db)
            assert job is not None
            await process_job(
                job,
                db=db,
                settings=settings,
                r2=r2,
                embedder=_FakeEmbedder(),
                probe_fn=_noop_probe,
            )
            src = await db["sources"].find_one({"_id": sid})
            assert src is not None and src["status"] == "ready"

        docx_chunks = [c for c in db["chunks"].docs if c["source_id"] == "src-docx"]
        pptx_chunks = [c for c in db["chunks"].docs if c["source_id"] == "src-pptx"]
        epub_chunks = [c for c in db["chunks"].docs if c["source_id"] == "src-epub"]

        assert [c["locator"] for c in docx_chunks] == [{"section": 1}, {"section": 2}]
        assert "Optimised | 42ms" in docx_chunks[1]["text"]

        assert [c["locator"] for c in pptx_chunks] == [{"slide": 1}, {"slide": 2}]
        assert "Speaker reminder: emphasize local FastEmbed" in pptx_chunks[1]["text"]

        # Verify spine order (<itemref idref="c2"/> then <itemref idref="c1"/>) and script/style removal
        assert [c["locator"] for c in epub_chunks] == [{"section": 1}, {"section": 2}]
        assert "First In Spine" in epub_chunks[0]["text"]
        assert "alert(1)" not in epub_chunks[1]["text"]

        # Verify Studio page_ranges cleanly filters DOCX section=2 & PPTX slide=1
        ctx = await build_studio_context(
            db=db,
            settings=settings,
            notebook_id="nb-1",
            studio_type="mindmap",
            source_ids=["src-docx", "src-pptx"],
            page_ranges=[
                PageRangeSpec(source_id="src-docx", from_unit=2, to_unit=2),
                PageRangeSpec(source_id="src-pptx", from_unit=1, to_unit=1),
            ],
            reranker=_FakeReranker(),
        )
        locs = [c.locator for c in ctx.citations]
        assert {"section": 2} in locs and {"section": 1} not in locs
        assert {"slide": 1} in locs and {"slide": 2} not in locs

    asyncio.run(_run())


def test_zip_security_rejects_traversal_symlinks_magic_and_bombs(tmp_path: Path) -> None:
    """Blocks invalid magic bytes, '../' traversal, POSIX symlinks, and uncompressed zip bombs."""
    fake_docx = tmp_path / "not_a_zip.docx"
    fake_docx.write_bytes(b"NOT_PK_HEADER")
    with pytest.raises(ValueError, match="missing PK zip signature"):
        parse_docx_sections(str(fake_docx), 1024 * 1024)

    traversal_epub = tmp_path / "traversal.epub"
    with zipfile.ZipFile(traversal_epub, "w") as zf:
        zf.writestr("../../etc/passwd", "root:x:0:0")
    with pytest.raises(ValueError, match="path traversal"):
        parse_epub_chapters(str(traversal_epub), 1024 * 1024)

    symlink_pptx = tmp_path / "symlink.pptx"
    with zipfile.ZipFile(symlink_pptx, "w") as zf:
        info = zipfile.ZipInfo("ppt/presentation.xml")
        info.create_system = 3  # Unix permissions
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/shadow")
    with pytest.raises(ValueError, match="symlink"):
        parse_pptx_slides(str(symlink_pptx), 1024 * 1024)

    bomb_epub = tmp_path / "bomb.epub"
    with zipfile.ZipFile(bomb_epub, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("OEBPS/ch1.xhtml", "<p>" + ("A" * 5000) + "</p>")
    with pytest.raises(ValueError, match="MAX_UNZIPPED_BYTES"):
        extract_rich_document_units(str(bomb_epub), "epub", max_unzipped_bytes=1024)
