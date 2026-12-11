"""Document chunking, streaming PDF extraction (pypdfium2), and Atlas readiness probe."""

from __future__ import annotations

import asyncio
import gc
import hashlib
import logging
import threading
import time
from typing import Any, Protocol
from uuid import uuid4

from bson.binary import Binary
from pymongo import UpdateOne
from pymongo.errors import OperationFailure

from app.config import Settings
from app.db import CHUNKS_VECTOR_INDEX_NAME
from app.schemas import normalize_locator, utc_now
from app.services.embeddings import (
    EmbedderProtocol,
    embed_texts_with_cache,
    text_sha256,
)

logger = logging.getLogger("workspace.ingest")

# PDFium is not thread-safe; serialize all calls under one lock.
_PDFIUM_LOCK = threading.Lock()
_MISSING_TESSERACT_WARNED = False


class OcrEngineProtocol(Protocol):
    """Protocol for OCR engines (allows deterministic unit tests)."""

    def extract_text(self, image: Any, langs: str) -> str: ...


class TesseractOcrEngine:
    """pytesseract wrapper handling missing system binary gracefully."""

    def extract_text(self, image: Any, langs: str) -> str:
        global _MISSING_TESSERACT_WARNED
        import pytesseract

        try:
            return pytesseract.image_to_string(image, lang=langs or "eng") or ""
        except pytesseract.TesseractNotFoundError:
            if not _MISSING_TESSERACT_WARNED:
                logger.warning(
                    "Tesseract OCR binary not found in PATH; scanned PDF OCR skipped."
                )
                _MISSING_TESSERACT_WARNED = True
            return ""
        except Exception as exc:
            logger.warning("Tesseract OCR failed on page image: %s", exc)
            return ""


def chunk_text(text: str, chunk_tokens: int, chunk_overlap: int) -> list[str]:
    """Split text into ~chunk_tokens (~4 chars/token) slices with overlap."""
    cleaned = text.strip()
    if not cleaned:
        return []

    max_chars = max(100, chunk_tokens * 4)
    overlap_chars = max(0, min(chunk_overlap * 4, max_chars // 2))
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    total = len(cleaned)
    while start < total:
        end = min(total, start + max_chars)
        if end < total:
            # Prefer breaking cleanly on paragraph, newline, or word space
            min_cut = start + max_chars // 2
            cut = -1
            for sep in ("\n\n", "\n", ". ", " "):
                pos = cleaned.rfind(sep, min_cut, end)
                if pos > cut:
                    cut = pos + len(sep)
            if cut > start:
                end = cut

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= total:
            break
        next_start = max(start + 1, end - overlap_chars)
        start = next_start

    return chunks


def validate_pdf_magic_bytes(file_path: str) -> None:
    """Verify file begins with PDF magic signature within first 1024 bytes."""
    with open(file_path, "rb") as fh:
        header = fh.read(1024)
    if b"%PDF-" not in header:
        raise ValueError("Invalid PDF file: missing %PDF- signature.")


def stream_file_sha256(file_path: str) -> str:
    """Compute SHA-256 of a potentially 1 GB file without reading it into RAM."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            digest.update(buf)
    return digest.hexdigest()


async def get_pdf_page_count(file_path: str) -> int:
    """Return PDF page count under the global PDFium lock."""

    def _count() -> int:
        import pypdfium2 as pdfium

        with _PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(file_path)
            try:
                return len(pdf)
            finally:
                pdf.close()

    return await asyncio.to_thread(_count)


async def extract_pdf_page_batch(
    file_path: str,
    start_page: int,
    end_page: int,
    *,
    ocr_min_chars: int = 50,
    ocr_dpi: int = 200,
    ocr_langs: str = "eng",
    ocr_engine: OcrEngineProtocol | None = None,
) -> list[tuple[int, str]]:
    """Extract 1-indexed [start_page, end_page] text with Tesseract OCR fallback under PDFium lock."""
    active_ocr = ocr_engine or TesseractOcrEngine()

    def _extract() -> list[tuple[int, str]]:
        import pypdfium2 as pdfium

        results: list[tuple[int, str]] = []
        render_scale = max(72, ocr_dpi) / 72.0
        with _PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(file_path)
            try:
                total = len(pdf)
                upper = min(end_page, total)
                for page_num in range(max(1, start_page), upper + 1):
                    page = pdf[page_num - 1]
                    textpage = page.get_textpage()
                    pil_img = None
                    bitmap = None
                    try:
                        text = textpage.get_text_range() or ""
                        if ocr_min_chars > 0 and len(text.strip()) < ocr_min_chars:
                            bitmap = page.render(scale=render_scale)
                            pil_img = bitmap.to_pil()
                            ocr_text = active_ocr.extract_text(pil_img, ocr_langs) or ""
                            if len(ocr_text.strip()) > len(text.strip()):
                                text = ocr_text
                    finally:
                        if pil_img is not None and hasattr(pil_img, "close"):
                            pil_img.close()
                        if bitmap is not None:
                            bitmap.close()
                        textpage.close()
                        page.close()
                    results.append((page_num, text))
            finally:
                pdf.close()
        gc.collect()
        return results

    return await asyncio.to_thread(_extract)


async def upsert_unit_chunks(
    *,
    db: Any,
    settings: Settings,
    notebook_id: str,
    source_id: str,
    source_type: str,
    title: str,
    url: str | None,
    units: list[tuple[dict[str, Any], str]],
    embedder: EmbedderProtocol | None = None,
) -> tuple[int, Binary | None]:
    """Chunk each unit without crossing boundaries, embed, and idempotently upsert."""
    prepared: list[tuple[dict[str, Any], str, str, str]] = []
    for raw_locator, unit_text in units:
        clean_loc, loc_key = normalize_locator(raw_locator)
        for piece in chunk_text(
            unit_text,
            chunk_tokens=settings.chunk_tokens,
            chunk_overlap=settings.chunk_overlap,
        ):
            prepared.append((clean_loc, loc_key, piece, text_sha256(piece)))

    if not prepared:
        return 0, None

    vectors = await embed_texts_with_cache(
        [item[2] for item in prepared],
        db=db,
        settings=settings,
        embedder=embedder,
    )

    now = utc_now()
    chunks_col = db["chunks"]
    ops: list[UpdateOne] = []
    for (clean_loc, loc_key, piece, t_hash), vec in zip(prepared, vectors):
        filt = {
            "source_id": source_id,
            "locator_key": loc_key,
            "text_hash": t_hash,
        }
        doc = {
            "_id": str(uuid4()),
            "notebook_id": notebook_id,
            "source_id": source_id,
            "source_type": source_type,
            "is_ephemeral": False,
            "locator": clean_loc,
            "locator_key": loc_key,
            "title": title,
            "url": url,
            "text": piece,
            "text_hash": t_hash,
            "embedding": vec,
            "created_at": now,
        }
        ops.append(UpdateOne(filt, {"$setOnInsert": doc}, upsert=True))

    if hasattr(chunks_col, "bulk_write"):
        await chunks_col.bulk_write(ops, ordered=False)
    else:
        for op in ops:
            await chunks_col.update_one(op._filter, op._doc, upsert=True)

    return len(prepared), vectors[0]


async def probe_vector_index(
    db: Any,
    source_id: str,
    probe_vector: Binary,
    timeout_sec: int,
    poll_interval_sec: float = 2.0,
) -> tuple[bool, str | None]:
    """Poll Atlas $vectorSearch until source chunks appear or timeout expires."""
    deadline = time.monotonic() + max(1, timeout_sec)
    pipeline = [
        {
            "$vectorSearch": {
                "index": CHUNKS_VECTOR_INDEX_NAME,
                "path": "embedding",
                "queryVector": probe_vector,
                "numCandidates": 10,
                "limit": 1,
                "filter": {"source_id": {"$eq": source_id}},
            }
        },
        {"$project": {"_id": 1}},
    ]

    while True:
        try:
            cursor = await db["chunks"].aggregate(pipeline)
            hits = await cursor.to_list(length=1)
            if hits:
                return True, None
        except OperationFailure as exc:
            logger.warning("Atlas $vectorSearch probe failed for %s: %s", source_id, exc)
            return False, "Vector search index unavailable during probe; chunks saved."

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return (
                False,
                "Vector index propagation timed out; chunks are saved and will appear shortly.",
            )
        await asyncio.sleep(min(poll_interval_sec, remaining))
