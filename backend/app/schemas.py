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
