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


class ConsensusPayload(BaseModel):
    """Structured community & multi-source consensus card (zero invented upvotes)."""

    verdict: str = Field(min_length=1, max_length=600)
    pros: list[str] = Field(default_factory=list, max_length=6)
    cons: list[str] = Field(default_factory=list, max_length=6)
    links: list[str] = Field(default_factory=list, max_length=12)
    item_count: int = Field(ge=0, default=0)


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
    consensus: ConsensusPayload | None = None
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
    "disagreement",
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


class ReportPayload(BaseModel):
    """Structured cited Markdown report (briefing | study_guide | faq)."""

    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1)


class FlashcardItem(BaseModel):
    """Single active-recall study flashcard."""

    front: str = Field(min_length=1, max_length=400)
    back: str = Field(min_length=1, max_length=1200)
    citation: str = ""


class FlashcardsPayload(BaseModel):
    """Flashcard deck saved on Studio artifacts."""

    cards: list[FlashcardItem] = Field(min_length=1, max_length=30)


class QuizQuestion(BaseModel):
    """4-option multiple choice quiz item with cited explanation."""

    question: str = Field(min_length=1, max_length=500)
    options: list[str] = Field(min_length=4, max_length=4)
    answer_index: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=1, max_length=1000)
    citation: str = ""


class QuizPayload(BaseModel):
    """Quiz saved on Studio artifacts."""

    questions: list[QuizQuestion] = Field(min_length=1, max_length=20)


class TableRowItem(BaseModel):
    """Single row inside a structured comparison/extraction Data Table."""

    cells: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class TablePayload(BaseModel):
    """Structured Data Table saved on Studio artifacts."""

    columns: list[str] = Field(min_length=2, max_length=10)
    rows: list[TableRowItem] = Field(min_length=1, max_length=50)


class DisagreementItem(BaseModel):
    """Single claim disagreement comparison across two evidence sides."""

    claim: str = Field(min_length=1, max_length=400)
    side_a: str = Field(min_length=1, max_length=600)
    cites_a: list[str] = Field(default_factory=list)
    side_b: str = Field(min_length=1, max_length=600)
    cites_b: list[str] = Field(default_factory=list)


class DisagreementPayload(BaseModel):
    """Structured cross-source Disagreement Finder artifact."""

    items: list[DisagreementItem] = Field(min_length=1, max_length=25)


class TimelineEventItem(BaseModel):
    """Single chronological event item with citation."""

    date: str = Field(min_length=1, max_length=80)
    event: str = Field(min_length=1, max_length=600)
    citation: str = ""


class TimelinePayload(BaseModel):
    """Chronological Timeline artifact."""

    events: list[TimelineEventItem] = Field(min_length=1, max_length=40)


class AudioDialogueTurn(BaseModel):
    """Single turn in a two-host (A | B) Audio Overview script."""

    speaker: Literal["A", "B"]
    text: str = Field(min_length=1, max_length=1200)


class AudioPayload(BaseModel):
    """Two-host Audio Overview script played via browser speechSynthesis."""

    turns: list[AudioDialogueTurn] = Field(min_length=2, max_length=40)


class SlideItem(BaseModel):
    """Single presentation slide with speaker notes and citations."""

    title: str = Field(min_length=1, max_length=180)
    bullets: list[str] = Field(min_length=1, max_length=8)
    notes: str = ""
    citations: list[str] = Field(default_factory=list)


class SlidesPayload(BaseModel):
    """Presentation Slide Deck artifact (exportable to .pptx)."""

    slides: list[SlideItem] = Field(min_length=1, max_length=25)
