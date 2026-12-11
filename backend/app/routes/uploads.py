"""Resumable Cloudflare R2 multipart upload routes with session byte enforcement."""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends

from app.auth import verify_app_token
from app.config import Settings, get_settings
from app.db import get_db
from app.schemas import (
    PresignedPartOut,
    UploadCompleteRequest,
    UploadCompleteResponse,
    UploadInitFileOut,
    UploadInitRequest,
    UploadInitResponse,
    WorkspaceError,
    utc_now,
)
from app.services.r2 import R2ServiceProtocol, get_r2_client

router = APIRouter(tags=["uploads"])

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(raw_name: str) -> str:
    base = Path(raw_name.replace("\\", "/")).name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._")
    return (cleaned[:120] or "upload.bin")


def get_r2_service(settings: Settings = Depends(get_settings)) -> R2ServiceProtocol:
    """FastAPI dependency returning R2 client (overridable in tests)."""
    return get_r2_client(settings)


@router.post("/notebooks/{notebook_id}/uploads/init", response_model=UploadInitResponse)
async def init_uploads(
    notebook_id: str,
    payload: UploadInitRequest,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    r2: R2ServiceProtocol = Depends(get_r2_service),
    settings: Settings = Depends(get_settings),
) -> UploadInitResponse:
    """Validate session size cap, open R2 multipart uploads, and return presigned part URLs."""
    notebook = await db["notebooks"].find_one({"_id": notebook_id})
    if notebook is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    existing_cursor = db["uploads"].find(
        {
            "notebook_id": notebook_id,
            "session_id": payload.session_id,
            "status": {"$in": ["initiated", "completed"]},
        },
        {"bytes": 1},
    )
    existing_docs = await existing_cursor.to_list(length=None)
    existing_bytes = sum(int(doc.get("bytes", 0)) for doc in existing_docs)
    incoming_bytes = sum(file.bytes for file in payload.files)

    if existing_bytes + incoming_bytes > settings.session_max_bytes:
        raise WorkspaceError(
            413,
            "too_large",
            f"Session total ({existing_bytes + incoming_bytes} bytes) exceeds SESSION_MAX_BYTES ({settings.session_max_bytes}).",
        )

    part_size_bytes = settings.upload_part_mb * 1024 * 1024
    results: list[UploadInitFileOut] = []

    for spec in payload.files:
        upload_id = str(uuid4())
        safe_name = _safe_filename(spec.filename)
        r2_key = f"notebooks/{notebook_id}/uploads/{upload_id}/{safe_name}"
        part_count = max(1, math.ceil(spec.bytes / part_size_bytes))

        multipart_id = await r2.create_multipart_upload(r2_key)
        parts: list[PresignedPartOut] = []
        try:
            for part_num in range(1, part_count + 1):
                presigned_url = await r2.presign_upload_part(
                    r2_key, multipart_id, part_num
                )
                parts.append(PresignedPartOut(part_number=part_num, url=presigned_url))
        except Exception:
            await r2.abort_multipart_upload(r2_key, multipart_id)
            raise

        doc = {
            "_id": upload_id,
            "notebook_id": notebook_id,
            "session_id": payload.session_id,
            "r2_key": r2_key,
            "filename": spec.filename,
            "source_type": spec.source_type,
            "bytes": spec.bytes,
            "multipart_id": multipart_id,
            "status": "initiated",
            "created_at": utc_now(),
        }
        await db["uploads"].insert_one(doc)
        results.append(
            UploadInitFileOut(
                upload_id=upload_id,
                r2_key=r2_key,
                filename=spec.filename,
                source_type=spec.source_type,
                bytes=spec.bytes,
                part_size_bytes=part_size_bytes,
                parts=parts,
            )
        )

    return UploadInitResponse(session_id=payload.session_id, uploads=results)


@router.post("/uploads/{upload_id}/complete", response_model=UploadCompleteResponse)
async def complete_upload(
    upload_id: str,
    payload: UploadCompleteRequest,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    r2: R2ServiceProtocol = Depends(get_r2_service),
    settings: Settings = Depends(get_settings),
) -> UploadCompleteResponse:
    """Complete R2 multipart upload, re-verify real object size, and enqueue ingestion job."""
    upload = await db["uploads"].find_one({"_id": upload_id})
    if upload is None:
        raise WorkspaceError(404, "not_found", f"Upload '{upload_id}' not found.")

    if upload.get("status") != "initiated":
        raise WorkspaceError(
            400,
            "bad_input",
            f"Upload '{upload_id}' cannot be completed from status '{upload.get('status')}'.",
        )

    r2_key = str(upload["r2_key"])
    multipart_id = str(upload["multipart_id"])
    parts_payload = [
        {"PartNumber": p.part_number, "ETag": p.etag} for p in payload.parts
    ]

    try:
        await r2.complete_multipart_upload(r2_key, multipart_id, parts_payload)
        actual_bytes = await r2.head_object_size(r2_key)
    except ClientError as exc:
        raise WorkspaceError(
            400,
            "bad_input",
            f"Failed to finalize R2 multipart upload: {exc.response.get('Error', {}).get('Message', str(exc))}",
        ) from exc

    if actual_bytes <= 0:
        await r2.delete_objects([r2_key])
        await db["uploads"].update_one(
            {"_id": upload_id}, {"$set": {"status": "aborted", "bytes": 0}}
        )
        raise WorkspaceError(400, "bad_input", "Uploaded file cannot be empty (0 bytes).")

    # Re-enforce SESSION_MAX_BYTES against actual object size in R2
    other_cursor = db["uploads"].find(
        {
            "notebook_id": upload["notebook_id"],
            "session_id": upload["session_id"],
            "status": {"$in": ["initiated", "completed"]},
            "_id": {"$ne": upload_id},
        },
        {"bytes": 1},
    )
    other_docs = await other_cursor.to_list(length=None)
    other_bytes = sum(int(doc.get("bytes", 0)) for doc in other_docs)

    if other_bytes + actual_bytes > settings.session_max_bytes:
        await r2.delete_objects([r2_key])
        await db["uploads"].update_one(
            {"_id": upload_id}, {"$set": {"status": "aborted", "bytes": actual_bytes}}
        )
        raise WorkspaceError(
            413,
            "too_large",
            f"Completed session size ({other_bytes + actual_bytes} bytes) exceeds SESSION_MAX_BYTES ({settings.session_max_bytes}).",
        )

    now = utc_now()
    await db["uploads"].update_one(
        {"_id": upload_id},
        {"$set": {"status": "completed", "bytes": actual_bytes, "completed_at": now}},
    )

    source_id = str(uuid4())
    source_doc = {
        "_id": source_id,
        "notebook_id": str(upload["notebook_id"]),
        "type": str(upload["source_type"]),
        "title": str(upload["filename"]),
        "url": None,
        "r2_key": r2_key,
        "content_hash": "",
        "status": "queued",
        "error": None,
        "index_warning": None,
        "total_pages": 0,
        "processed_pages": 0,
        "last_processed_page": 0,
        "summary": "",
        "key_topics": [],
        "created_at": now,
    }
    await db["sources"].insert_one(source_doc)

    job_id = str(uuid4())
    job_doc = {
        "_id": job_id,
        "source_id": source_id,
        "state": "queued",
        "lease_until": None,
        "attempts": 0,
        "created_at": now,
    }
    await db["jobs"].insert_one(job_doc)

    return UploadCompleteResponse(
        upload_id=upload_id,
        source_id=source_id,
        job_id=job_id,
        status="queued",
        bytes=actual_bytes,
    )


@router.post("/uploads/{upload_id}/abort")
async def abort_upload(
    upload_id: str,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    r2: R2ServiceProtocol = Depends(get_r2_service),
) -> dict[str, object]:
    """Abort an initiated R2 multipart upload."""
    upload = await db["uploads"].find_one({"_id": upload_id})
    if upload is None:
        raise WorkspaceError(404, "not_found", f"Upload '{upload_id}' not found.")

    if upload.get("status") == "completed":
        raise WorkspaceError(400, "bad_input", "Cannot abort an already completed upload.")

    if upload.get("status") == "initiated":
        await r2.abort_multipart_upload(
            str(upload["r2_key"]), str(upload["multipart_id"])
        )
        await db["uploads"].update_one(
            {"_id": upload_id}, {"$set": {"status": "aborted"}}
        )

    return {"aborted": True, "upload_id": upload_id}
