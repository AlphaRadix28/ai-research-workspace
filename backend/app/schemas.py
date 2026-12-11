"""Shared Pydantic v2 schemas, error models, and canonical locator utilities."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ErrorCode = Literal[
    "unauthorized",
    "not_found",
    "bad_input",
    "too_large",
    "rate_limited",
]

BinarySourceType = Literal["pdf", "docx", "pptx", "epub", "audio", "repo"]
DirectSourceType = Literal["url", "text", "note", "repo", "youtube"]
SourceStatus = Literal["queued", "processing", "indexing", "ready", "error"]


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class ErrorResponse(BaseModel):
    """Unified API error payload."""

    code: ErrorCode
    message: str
    retry_after: int | None = None


class WorkspaceError(Exception):
    """Domain exception mapped to structured ErrorResponse JSON."""

    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        message: str,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after


class Locator(BaseModel):
    """Canonical source position metadata across all document types."""

    page: int | None = None
    slide: int | None = None
    section: int | None = None
    path: str | None = None
    lines: str | None = None
    t_start: float | None = None


def normalize_locator(locator: Locator | dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Strip None fields and build deterministic JSON locator_key for unique indexing."""
    raw = locator.model_dump() if isinstance(locator, Locator) else dict(locator)
    cleaned = {k: v for k, v in raw.items() if v is not None}
    key = json.dumps(cleaned, sort_keys=True, separators=(",", ":"))
    return cleaned, key


class Citation(BaseModel):
    """Self-contained citation snapshot saved with messages and artifacts."""

    sid: str
    source_type: str
    title: str
    url: str | None = None
    locator: dict[str, Any] = Field(default_factory=dict)
    text: str


class NotebookCreate(BaseModel):
    """Request body for creating a notebook."""

    title: str = Field(min_length=1, max_length=200)

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class NotebookOut(BaseModel):
    """Serialized notebook resource."""

    id: str
    title: str
    created_at: datetime


class NotebookListOut(BaseModel):
    """List response for notebooks."""

    notebooks: list[NotebookOut]


class UploadFileSpec(BaseModel):
    """Single file descriptor for multipart upload initialization."""

    filename: str = Field(min_length=1, max_length=255)
    bytes: int = Field(gt=0)
    source_type: BinarySourceType

    @field_validator("filename", mode="before")
    @classmethod
    def _strip_filename(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class UploadInitRequest(BaseModel):
    """Request body for POST /notebooks/{id}/uploads/init."""

    session_id: str = Field(min_length=1, max_length=128)
    files: list[UploadFileSpec] = Field(min_length=1, max_length=50)

    @field_validator("session_id", mode="before")
    @classmethod
    def _strip_session(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class PresignedPartOut(BaseModel):
    """Presigned R2 PUT URL for one multipart chunk."""

    part_number: int
    url: str


class UploadInitFileOut(BaseModel):
    """Initialized multipart upload metadata + presigned URLs for one file."""

    upload_id: str
    r2_key: str
    filename: str
    source_type: BinarySourceType
    bytes: int
    part_size_bytes: int
    parts: list[PresignedPartOut]


class UploadInitResponse(BaseModel):
    """Batch response from uploads/init."""

    session_id: str
    uploads: list[UploadInitFileOut]


class CompletedPartIn(BaseModel):
    """Completed S3/R2 multipart ETag pair."""

    part_number: int = Field(ge=1)
    etag: str = Field(min_length=1)


class UploadCompleteRequest(BaseModel):
    """Request body for POST /uploads/{id}/complete."""

    parts: list[CompletedPartIn] = Field(min_length=1)


class UploadCompleteResponse(BaseModel):
    """Response after completing multipart upload and queuing ingestion job."""

    upload_id: str
    source_id: str
    job_id: str
    status: SourceStatus
    bytes: int


class SourceCreateRequest(BaseModel):
    """Request body for POST /notebooks/{id}/sources."""

    type: DirectSourceType
    title: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=2048)
    content: str | None = None

    @field_validator("title", "url", mode="before")
    @classmethod
    def _strip_opt_str(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value


class SourceOut(BaseModel):
    """Serialized notebook source item."""

    id: str
    notebook_id: str
    type: str
    title: str
    url: str | None = None
    status: SourceStatus
    error: str | None = None
    index_warning: str | None = None
    total_pages: int = 0
    processed_pages: int = 0
    last_processed_page: int = 0
    summary: str = ""
    key_topics: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class SourceListOut(BaseModel):
    """List response for notebook sources."""

    sources: list[SourceOut]
