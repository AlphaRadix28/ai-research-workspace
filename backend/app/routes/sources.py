"""Notebook source listing, direct intake (url/text/note), deletion, and retry."""

from __future__ import annotations

import hashlib
from typing import Any, Awaitable, Callable
from uuid import uuid4

from fastapi import APIRouter, Depends, status
from pymongo import DESCENDING

from app.auth import verify_app_token
from app.config import Settings, get_settings
from app.db import get_db
from app.routes.notebooks import R2DeleteHook, get_r2_delete_hook
from app.schemas import (
    SourceCreateRequest,
    SourceListOut,
    SourceOut,
    WorkspaceError,
    utc_now,
)
from app.services.media_parsers import fetch_youtube_transcript_units
from app.services.repo_ingester import clone_and_parse_git_repo
from app.services.url_fetcher import fetch_url_via_jina

router = APIRouter(tags=["sources"])

RepoCloneFn = Callable[
    [str, Settings],
    Awaitable[tuple[str, list[tuple[dict[str, Any], str]], str]],
]
YouTubeFetchFn = Callable[
    [str, Settings],
    Awaitable[tuple[str, str, list[tuple[dict[str, Any], str]], str]],
]


def get_repo_cloner() -> RepoCloneFn:
    """Dependency returning git repo shallow-clone helper (overridable in tests)."""

    async def _clone(
        url: str, settings: Settings
    ) -> tuple[str, list[tuple[dict[str, Any], str]], str]:
        return await clone_and_parse_git_repo(url, settings=settings)

    return _clone


def get_youtube_fetcher() -> YouTubeFetchFn:
    """Dependency returning YouTube caption fetcher (overridable in tests)."""

    async def _fetch(
        url: str, settings: Settings
    ) -> tuple[str, str, list[tuple[dict[str, Any], str]], str]:
        return await fetch_youtube_transcript_units(url, settings=settings)

    return _fetch


def _to_source_out(doc: dict[str, Any]) -> SourceOut:
    return SourceOut(
        id=str(doc["_id"]),
        notebook_id=str(doc["notebook_id"]),
        type=str(doc["type"]),
        title=str(doc["title"]),
        url=doc.get("url"),
        status=doc.get("status", "queued"),
        error=doc.get("error"),
        index_warning=doc.get("index_warning"),
        total_pages=int(doc.get("total_pages", 0)),
        processed_pages=int(doc.get("processed_pages", 0)),
        last_processed_page=int(doc.get("last_processed_page", 0)),
        summary=str(doc.get("summary", "")),
        key_topics=[str(t) for t in doc.get("key_topics", [])],
        created_at=doc.get("created_at"),
    )


@router.get("/notebooks/{notebook_id}/sources", response_model=SourceListOut)
async def list_sources(
    notebook_id: str,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
) -> SourceListOut:
    """List all saved sources in a notebook."""
    notebook = await db["notebooks"].find_one({"_id": notebook_id})
    if notebook is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    cursor = db["sources"].find({"notebook_id": notebook_id}).sort("created_at", DESCENDING)
    docs = await cursor.to_list(length=None)
    return SourceListOut(sources=[_to_source_out(doc) for doc in docs])


@router.post(
    "/notebooks/{notebook_id}/sources",
    response_model=SourceOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_source(
    notebook_id: str,
    payload: SourceCreateRequest,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    settings: Settings = Depends(get_settings),
    repo_cloner: RepoCloneFn = Depends(get_repo_cloner),
    youtube_fetcher: YouTubeFetchFn = Depends(get_youtube_fetcher),
) -> SourceOut:
    """Create a direct source (url, text, note, repo git URL, or youtube URL)."""
    notebook = await db["notebooks"].find_one({"_id": notebook_id})
    if notebook is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    text: str | None = None
    raw_units: list[dict[str, Any]] | None = None
    total_pages = 1

    if payload.type == "repo":
        if not payload.url:
            raise WorkspaceError(400, "bad_input", "A valid public http(s) git URL is required.")
        repo_title, units, content_hash = await repo_cloner(payload.url, settings)
        title = payload.title or repo_title
        source_url = payload.url
        raw_units = [{"locator": loc, "text": txt} for loc, txt in units]
        total_pages = max(1, len(raw_units))
    elif payload.type == "youtube":
        if not payload.url:
            raise WorkspaceError(400, "bad_input", "A valid YouTube URL is required.")
        yt_title, safe_url, units, content_hash = await youtube_fetcher(
            payload.url, settings
        )
        title = payload.title or yt_title
        source_url = safe_url
        raw_units = [{"locator": loc, "text": txt} for loc, txt in units]
        total_pages = max(1, len(raw_units))
    elif payload.type == "url":
        if not payload.url:
            raise WorkspaceError(400, "bad_input", "A valid http(s) URL is required.")
        fetched_title, text = await fetch_url_via_jina(payload.url, db=db, settings=settings)
        title = payload.title or fetched_title
        source_url = payload.url
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    else:
        raw_text = (payload.content or "").strip()
        if not raw_text:
            raise WorkspaceError(400, "bad_input", "Content text cannot be empty.")
        text = raw_text
        title = payload.title or ("Saved Note" if payload.type == "note" else "Pasted Text")
        source_url = None
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

    now = utc_now()
    source_id = str(uuid4())

    source_doc: dict[str, Any] = {
        "_id": source_id,
        "notebook_id": notebook_id,
        "type": payload.type,
        "title": title[:255],
        "url": source_url,
        "r2_key": None,
        "content_hash": content_hash,
        "status": "queued",
        "error": None,
        "index_warning": None,
        "total_pages": total_pages,
        "processed_pages": 0,
        "last_processed_page": 0,
        "summary": "",
        "key_topics": [],
        "created_at": now,
    }
    if text is not None:
        source_doc["raw_text"] = text
    if raw_units is not None:
        source_doc["raw_units"] = raw_units
    await db["sources"].insert_one(source_doc)

    job_doc = {
        "_id": str(uuid4()),
        "source_id": source_id,
        "state": "queued",
        "lease_until": None,
        "attempts": 0,
        "created_at": now,
    }
    await db["jobs"].insert_one(job_doc)
    return _to_source_out(source_doc)


@router.delete("/sources/{source_id}")
async def delete_source(
    source_id: str,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    r2_delete: R2DeleteHook = Depends(get_r2_delete_hook),
) -> dict[str, object]:
    """Delete a source, its chunks, jobs, and any backing R2 object."""
    source = await db["sources"].find_one({"_id": source_id})
    if source is None:
        raise WorkspaceError(404, "not_found", f"Source '{source_id}' not found.")

    await db["chunks"].delete_many({"source_id": source_id})
    await db["jobs"].delete_many({"source_id": source_id})
    await db["sources"].delete_one({"_id": source_id})

    r2_key = source.get("r2_key")
    if r2_key:
        await db["uploads"].delete_many({"r2_key": str(r2_key)})
        await r2_delete([str(r2_key)])

    return {"deleted": True, "id": source_id}


@router.post("/sources/{source_id}/retry", response_model=SourceOut)
async def retry_source(
    source_id: str,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
) -> SourceOut:
    """Re-queue a failed or interrupted source ingestion job."""
    source = await db["sources"].find_one({"_id": source_id})
    if source is None:
        raise WorkspaceError(404, "not_found", f"Source '{source_id}' not found.")

    now = utc_now()
    await db["sources"].update_one(
        {"_id": source_id},
        {"$set": {"status": "queued", "error": None}},
    )
    await db["jobs"].update_many(
        {"source_id": source_id},
        {"$set": {"state": "queued", "lease_until": None, "updated_at": now}},
    )
    existing_job = await db["jobs"].find_one({"source_id": source_id})
    if existing_job is None:
        await db["jobs"].insert_one(
            {
                "_id": str(uuid4()),
                "source_id": source_id,
                "state": "queued",
                "lease_until": None,
                "attempts": 0,
                "created_at": now,
            }
        )

    updated = await db["sources"].find_one({"_id": source_id})
    assert updated is not None
    return _to_source_out(updated)
