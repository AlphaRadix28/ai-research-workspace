"""Notebook CRUD and cascade delete routes."""

from __future__ import annotations

from typing import Any, Awaitable, Callable
from uuid import uuid4

from fastapi import APIRouter, Depends, status
from pymongo import DESCENDING

from app.auth import verify_app_token
from app.config import Settings, get_settings
from app.db import get_db
from app.schemas import (
    NotebookCreate,
    NotebookListOut,
    NotebookOut,
    WorkspaceError,
    utc_now,
)
from app.services.r2 import get_r2_client

router = APIRouter(prefix="/notebooks", tags=["notebooks"])

R2DeleteHook = Callable[[list[str]], Awaitable[None]]


def get_r2_delete_hook(settings: Settings = Depends(get_settings)) -> R2DeleteHook:
    """FastAPI dependency returning R2 deletion hook (overridable in tests)."""

    async def _delete(keys: list[str]) -> None:
        if not keys:
            return
        client = get_r2_client(settings)
        await client.delete_objects(keys)

    return _delete


@router.get("", response_model=NotebookListOut)
async def list_notebooks(
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
) -> NotebookListOut:
    """Return all notebooks ordered newest first."""
    cursor = db["notebooks"].find({}).sort("created_at", DESCENDING)
    docs = await cursor.to_list(length=None)
    items = [
        NotebookOut(
            id=str(doc["_id"]),
            title=str(doc["title"]),
            created_at=doc["created_at"],
        )
        for doc in docs
    ]
    return NotebookListOut(notebooks=items)


@router.post("", response_model=NotebookOut, status_code=status.HTTP_201_CREATED)
async def create_notebook(
    payload: NotebookCreate,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
) -> NotebookOut:
    """Create a new notebook."""
    notebook_id = str(uuid4())
    created_at = utc_now()
    doc = {
        "_id": notebook_id,
        "title": payload.title,
        "created_at": created_at,
    }
    await db["notebooks"].insert_one(doc)
    return NotebookOut(id=notebook_id, title=payload.title, created_at=created_at)


@router.delete("/{notebook_id}")
async def delete_notebook(
    notebook_id: str,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    r2_delete: R2DeleteHook = Depends(get_r2_delete_hook),
) -> dict[str, object]:
    """Delete a notebook and cascade across sources, jobs, chunks, messages, artifacts, uploads, and R2."""
    existing = await db["notebooks"].find_one({"_id": notebook_id})
    if existing is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    sources_cursor = db["sources"].find(
        {"notebook_id": notebook_id},
        {"_id": 1, "r2_key": 1},
    )
    source_docs = await sources_cursor.to_list(length=None)
    source_ids = [str(doc["_id"]) for doc in source_docs]

    uploads_cursor = db["uploads"].find(
        {"notebook_id": notebook_id},
        {"r2_key": 1},
    )
    upload_docs = await uploads_cursor.to_list(length=None)

    r2_keys = sorted(
        {
            str(doc["r2_key"])
            for doc in [*source_docs, *upload_docs]
            if doc.get("r2_key")
        }
    )

    if source_ids:
        await db["jobs"].delete_many({"source_id": {"$in": source_ids}})

    for collection_name in ("chunks", "sources", "uploads", "messages", "artifacts"):
        await db[collection_name].delete_many({"notebook_id": notebook_id})

    await db["notebooks"].delete_one({"_id": notebook_id})

    if r2_keys:
        await r2_delete(r2_keys)

    return {
        "deleted": True,
        "id": notebook_id,
        "deleted_sources": len(source_ids),
        "r2_keys_cleaned": len(r2_keys),
    }
