"""Resumable background ingestion worker with atomic Mongo job leasing and checkpoints."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import gc
import logging
import os
import signal
import tempfile
from typing import Any, Awaitable, Callable

from bson.binary import Binary
from pymongo import ASCENDING, AsyncMongoClient, ReturnDocument

from app.config import Settings, get_settings
from app.db import ensure_standard_indexes
from app.schemas import utc_now
from app.services.embeddings import EmbedderProtocol, pack_vector
from app.services.ingest import (
    OcrEngineProtocol,
    extract_pdf_page_batch,
    get_pdf_page_count,
    probe_vector_index,
    stream_file_sha256,
    upsert_unit_chunks,
    validate_pdf_magic_bytes,
)
from app.services.media_parsers import AudioTranscriberProtocol, extract_audio_units
from app.services.parsers import extract_rich_document_units
from app.services.repo_ingester import parse_repo_zip
from app.services.r2 import R2ServiceProtocol, get_r2_client
from app.services.llm import LLMRouter
from app.services.summaries import generate_source_summary

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("workspace.worker")

ProbeFn = Callable[[Any, str, Binary, int], Awaitable[tuple[bool, str | None]]]


async def claim_next_job(
    db: Any, lease_seconds: int = 120
) -> dict[str, Any] | None:
    """Atomically lease the oldest queued job or an expired running job."""
    now = utc_now()
    lease_until = now + timedelta(seconds=lease_seconds)
    return await db["jobs"].find_one_and_update(
        {
            "$or": [
                {"state": "queued"},
                {"state": "running", "lease_until": {"$lt": now}},
            ]
        },
        {
            "$set": {
                "state": "running",
                "lease_until": lease_until,
                "updated_at": now,
            },
            "$inc": {"attempts": 1},
        },
        sort=[("created_at", ASCENDING)],
        return_document=ReturnDocument.AFTER,
    )


async def _renew_lease(db: Any, job_id: str, lease_seconds: int) -> None:
    now = utc_now()
    await db["jobs"].update_one(
        {"_id": job_id},
        {
            "$set": {
                "lease_until": now + timedelta(seconds=lease_seconds),
                "updated_at": now,
            }
        },
    )


async def _process_unit_batch(
    *,
    db: Any,
    settings: Settings,
    job_id: str,
    source_id: str,
    notebook_id: str,
    source_type: str,
    title: str,
    url: str | None,
    batch_units: list[tuple[dict[str, Any], str]],
    batch_end: int,
    embedder: EmbedderProtocol | None,
    lease_seconds: int,
    probe_vec: Binary | None,
) -> Binary | None:
    """Embed/upsert one unit batch, persist checkpoint, renew lease, and collect garbage."""
    _, first_vec = await upsert_unit_chunks(
        db=db,
        settings=settings,
        notebook_id=notebook_id,
        source_id=source_id,
        source_type=source_type,
        title=title,
        url=url,
        units=batch_units,
        embedder=embedder,
    )
    if probe_vec is None and first_vec is not None:
        probe_vec = first_vec

    await db["sources"].update_one(
        {"_id": source_id},
        {
            "$set": {
                "processed_pages": batch_end,
                "last_processed_page": batch_end,
            }
        },
    )
    await _renew_lease(db, job_id, lease_seconds)
    del batch_units
    gc.collect()
    return probe_vec


async def process_job(
    job: dict[str, Any],
    *,
    db: Any,
    settings: Settings,
    r2: R2ServiceProtocol | None = None,
    embedder: EmbedderProtocol | None = None,
    probe_fn: ProbeFn = probe_vector_index,
    llm_router: LLMRouter | None = None,
    ocr_engine: OcrEngineProtocol | None = None,
    audio_transcriber: AudioTranscriberProtocol | None = None,
    lease_seconds: int = 120,
) -> None:
    """Execute one ingestion job with batch checkpointing and guaranteed temp cleanup."""
    job_id = str(job["_id"])
    source_id = str(job["source_id"])
    source = await db["sources"].find_one({"_id": source_id})
    if source is None:
        await db["jobs"].update_one(
            {"_id": job_id}, {"$set": {"state": "done", "updated_at": utc_now()}}
        )
        return

    notebook_id = str(source["notebook_id"])
    source_type = str(source["type"])
    title = str(source["title"])
    url = source.get("url")
    r2_key = source.get("r2_key")

    tmp_path: str | None = None
    probe_vec: Binary | None = None

    try:
        if r2_key:
            allowed_binary = {"pdf", "docx", "pptx", "epub", "repo", "audio"}
            if source_type not in allowed_binary:
                raise ValueError(f"Unsupported binary source type: '{source_type}'.")
            active_r2 = r2 or get_r2_client(settings)
            suffix = ".zip" if source_type == "repo" else f".{source_type}"
            fd, tmp_path = tempfile.mkstemp(prefix="ingest_", suffix=suffix)
            os.close(fd)
            await active_r2.download_to_file(str(r2_key), tmp_path)

            content_hash = await asyncio.to_thread(stream_file_sha256, tmp_path)
            batch_size = max(1, settings.ingest_batch_pages)
            start_page = int(source.get("last_processed_page", 0)) + 1

            if source_type == "pdf":
                validate_pdf_magic_bytes(tmp_path)
                total_pages = await get_pdf_page_count(tmp_path)
                await db["sources"].update_one(
                    {"_id": source_id},
                    {
                        "$set": {
                            "status": "processing",
                            "total_pages": total_pages,
                            "content_hash": content_hash,
                            "error": None,
                        }
                    },
                )
                for batch_start in range(start_page, total_pages + 1, batch_size):
                    batch_end = min(total_pages, batch_start + batch_size - 1)
                    pages = await extract_pdf_page_batch(
                        tmp_path,
                        batch_start,
                        batch_end,
                        ocr_min_chars=settings.ocr_min_chars,
                        ocr_dpi=settings.ocr_dpi,
                        ocr_langs=settings.ocr_langs,
                        ocr_engine=ocr_engine,
                    )
                    probe_vec = await _process_unit_batch(
                        db=db,
                        settings=settings,
                        job_id=job_id,
                        source_id=source_id,
                        notebook_id=notebook_id,
                        source_type=source_type,
                        title=title,
                        url=url,
                        batch_units=[({"page": p_num}, txt) for p_num, txt in pages],
                        batch_end=batch_end,
                        embedder=embedder,
                        lease_seconds=lease_seconds,
                        probe_vec=probe_vec,
                    )
            else:
                if source_type == "repo":
                    rich_units = await asyncio.to_thread(
                        parse_repo_zip,
                        tmp_path,
                        settings.max_unzipped_bytes,
                        chunk_tokens=settings.chunk_tokens,
                    )
                elif source_type == "audio":
                    rich_units = await extract_audio_units(
                        tmp_path,
                        whisper_model=settings.whisper_model,
                        chunk_tokens=settings.chunk_tokens,
                        transcriber=audio_transcriber,
                    )
                else:
                    rich_units = await asyncio.to_thread(
                        extract_rich_document_units,
                        tmp_path,
                        source_type,
                        settings.max_unzipped_bytes,
                    )
                total_pages = len(rich_units)
                await db["sources"].update_one(
                    {"_id": source_id},
                    {
                        "$set": {
                            "status": "processing",
                            "total_pages": total_pages,
                            "content_hash": content_hash,
                            "error": None,
                        }
                    },
                )
                for batch_start in range(start_page, total_pages + 1, batch_size):
                    batch_end = min(total_pages, batch_start + batch_size - 1)
                    probe_vec = await _process_unit_batch(
                        db=db,
                        settings=settings,
                        job_id=job_id,
                        source_id=source_id,
                        notebook_id=notebook_id,
                        source_type=source_type,
                        title=title,
                        url=url,
                        batch_units=rich_units[batch_start - 1 : batch_end],
                        batch_end=batch_end,
                        embedder=embedder,
                        lease_seconds=lease_seconds,
                        probe_vec=probe_vec,
                    )
        elif isinstance(source.get("raw_units"), list):
            # Multi-unit direct source (public git repo URL or YouTube transcript)
            raw_units = [
                (dict(u.get("locator") or {}), str(u.get("text") or ""))
                for u in source["raw_units"]
                if str(u.get("text") or "").strip()
            ]
            total_units = len(raw_units)
            await db["sources"].update_one(
                {"_id": source_id},
                {"$set": {"status": "processing", "total_pages": total_units, "error": None}},
            )
            batch_size = max(1, settings.ingest_batch_pages)
            start_unit = int(source.get("last_processed_page", 0)) + 1
            for batch_start in range(start_unit, total_units + 1, batch_size):
                batch_end = min(total_units, batch_start + batch_size - 1)
                probe_vec = await _process_unit_batch(
                    db=db,
                    settings=settings,
                    job_id=job_id,
                    source_id=source_id,
                    notebook_id=notebook_id,
                    source_type=source_type,
                    title=title,
                    url=url,
                    batch_units=raw_units[batch_start - 1 : batch_end],
                    batch_end=batch_end,
                    embedder=embedder,
                    lease_seconds=lease_seconds,
                    probe_vec=probe_vec,
                )
            await db["sources"].update_one(
                {"_id": source_id},
                {"$unset": {"raw_units": ""}},
            )
        else:
            # Inline text / url / note source queued in Phase 3
            raw_text = str(source.get("raw_text") or "")
            await db["sources"].update_one(
                {"_id": source_id},
                {"$set": {"status": "processing", "total_pages": 1, "error": None}},
            )
            _, first_vec = await upsert_unit_chunks(
                db=db,
                settings=settings,
                notebook_id=notebook_id,
                source_id=source_id,
                source_type=source_type,
                title=title,
                url=url,
                units=[({"section": 1}, raw_text)],
                embedder=embedder,
            )
            probe_vec = first_vec
            await db["sources"].update_one(
                {"_id": source_id},
                {
                    "$set": {"processed_pages": 1, "last_processed_page": 1},
                    "$unset": {"raw_text": ""},
                },
            )

        chunk_count = await db["chunks"].count_documents({"source_id": source_id})
        if chunk_count == 0:
            await db["sources"].update_one(
                {"_id": source_id},
                {
                    "$set": {
                        "status": "error",
                        "processed_pages": 0,
                        "last_processed_page": 0,
                        "error": "No extractable text found (including OCR fallback).",
                    }
                },
            )
            await db["jobs"].update_one(
                {"_id": job_id},
                {"$set": {"state": "done", "updated_at": utc_now()}},
            )
            return

        if probe_vec is None:
            sample_chunk = await db["chunks"].find_one({"source_id": source_id})
            raw_emb = sample_chunk.get("embedding") if sample_chunk else None
            if isinstance(raw_emb, Binary):
                probe_vec = raw_emb
            elif raw_emb is not None:
                probe_vec = pack_vector(raw_emb)

        await db["sources"].update_one(
            {"_id": source_id},
            {"$set": {"status": "indexing"}},
        )

        index_warning: str | None = None
        if probe_vec is not None:
            _, index_warning = await probe_fn(
                db, source_id, probe_vec, settings.index_probe_timeout_sec
            )

        await db["sources"].update_one(
            {"_id": source_id},
            {
                "$set": {
                    "status": "ready",
                    "error": None,
                    "index_warning": index_warning,
                }
            },
        )
        await generate_source_summary(
            source_id=source_id,
            title=title,
            db=db,
            settings=settings,
            llm_router=llm_router,
        )
        await db["jobs"].update_one(
            {"_id": job_id},
            {"$set": {"state": "done", "updated_at": utc_now()}},
        )
    except Exception as exc:
        logger.exception("Job %s failed for source %s", job_id, source_id)
        await db["sources"].update_one(
            {"_id": source_id},
            {"$set": {"status": "error", "error": str(exc)[:500]}},
        )
        await db["jobs"].update_one(
            {"_id": job_id},
            {"$set": {"state": "failed", "updated_at": utc_now()}},
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


async def run_worker(poll_interval_sec: float = 2.0) -> None:
    """Poll MongoDB jobs until shutdown signal."""
    settings = get_settings()
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    if not settings.mongodb_uri:
        logger.info("MONGODB_URI not configured; worker waiting for shutdown.")
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_sec)
            except TimeoutError:
                continue
        return

    uri, db_name = settings.require_mongo()
    client: AsyncMongoClient = AsyncMongoClient(uri, tz_aware=True)
    db = client[db_name]
    await client.admin.command("ping")
    await ensure_standard_indexes(db)
    logger.info("Worker connected to MongoDB '%s' and polling jobs.", db_name)

    try:
        while not stop_event.is_set():
            job = await claim_next_job(db)
            if job is not None:
                await process_job(job, db=db, settings=settings)
                continue
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_sec)
            except TimeoutError:
                continue
    finally:
        await client.close()
        logger.info("Worker shut down cleanly.")


# Backwards-compatible alias for Phase 1 idle-loop test when MONGODB_URI is empty
async def run_idle_worker(poll_interval_sec: float = 5.0) -> None:
    await run_worker(poll_interval_sec=poll_interval_sec)


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
