"""Shared Pydantic v2 schemas, error models, and canonical locator utilities."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


ResearchMode = Literal["research", "optimised"]


class TraceStep(BaseModel):
    """Execution trace item streamed over SSE and stored on assistant messages."""

    step: str
    status: Literal["start", "ok", "warn", "error"]
    ms: int | None = None
    detail: str | None = None


class PlanPayload(BaseModel):
    """Optional query plan supplied to POST /notebooks/{id}/research or returned by /plan."""

    queries: list[str] = Field(default_factory=list, max_length=3)
    sources: list[str] = Field(default_factory=list)


class PlanRequest(BaseModel):
    """Request body for POST /notebooks/{id}/plan."""

    question: str = Field(min_length=1, max_length=4000)
    toggles: list[str] = Field(default_factory=list)

    @field_validator("question", mode="before")
    @classmethod
    def _strip_question(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class ResearchRequest(BaseModel):
    """Request body for POST /notebooks/{id}/research."""

    question: str = Field(min_length=1, max_length=4000)
    mode: ResearchMode = "research"
    source_ids: list[str] = Field(default_factory=list)
    toggles: list[str] = Field(default_factory=list)
    plan: PlanPayload | None = None

    @field_validator("question", mode="before")
    @classmethod
    def _strip_question(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class MessageOut(BaseModel):
    """Serialized conversation turn returned by GET /notebooks/{id}/messages."""

    id: str
    notebook_id: str
    role: Literal["user", "assistant"]
    mode: str | None = None
    content: str
    citations: list[Citation] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    plan: PlanPayload | None = None
    model: str | None = None
    created_at: datetime


class MessageListOut(BaseModel):
    """List response for notebook chat messages."""

    messages: list[MessageOut]


ReportKind = Literal["briefing", "study_guide", "faq"]
StudioOutputType = Literal[
    "mindmap",
    "report",
    "flashcards",
    "quiz",
    "table",
    "timeline",
    "slides",
    "audio",
]


class PageRangeSpec(BaseModel):
    """Numeric unit range scope [{source_id, from, to}] for paginated sources."""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(min_length=1)
    from_unit: int = Field(alias="from", ge=1)
    to_unit: int = Field(alias="to", ge=1)

    @model_validator(mode="after")
    def _validate_bounds(self) -> "PageRangeSpec":
        if self.to_unit < self.from_unit:
            raise ValueError("'to' must be greater than or equal to 'from'.")
        return self


class StudioRequest(BaseModel):
    """Request body for POST /notebooks/{id}/studio/{type}."""

    source_ids: list[str] = Field(default_factory=list)
    page_ranges: list[PageRangeSpec] = Field(default_factory=list)
    instruction: str | None = Field(default=None, max_length=1000)
    report_kind: ReportKind | None = None

    @field_validator("instruction", mode="before")
    @classmethod
    def _clean_instruction(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class MindMapNode(BaseModel):
    """Single node inside an interactive Mind Map tree."""

    id: str = Field(min_length=1, max_length=64)
    parent_id: str | None = None
    label: str = Field(min_length=1, max_length=140)
    summary: str = Field(min_length=1, max_length=800)
    citations: list[str] = Field(default_factory=list)


class MindMapPayload(BaseModel):
    """Validated hierarchical Mind Map data."""

    nodes: list[MindMapNode] = Field(min_length=1, max_length=60)


class ArtifactOut(BaseModel):
    """Persisted Studio output artifact."""

    id: str
    notebook_id: str
    type: str
    cache_key: str
    data: dict[str, Any]
    citations: list[Citation] = Field(default_factory=list)
    created_at: datetime


class ArtifactListOut(BaseModel):
    """List response for GET /notebooks/{id}/artifacts."""

    artifacts: list[ArtifactOut]
