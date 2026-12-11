"""Studio generation routes (POST /studio/{type} with caching) and artifact listing."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from pymongo import DESCENDING

from app.auth import verify_app_token
from app.config import Settings, get_settings
from app.db import get_db
from app.schemas import (
    ArtifactListOut,
    ArtifactOut,
    Citation,
    StudioOutputType,
    StudioRequest,
    WorkspaceError,
    utc_now,
)
from app.services.llm import LLMRouter
from app.services.mindmap import generate_mindmap_payload
from app.services.retrieval import RerankerProtocol
from app.services.studio_context import build_studio_context, prepare_studio_scope
from app.services.study_studio import (
    generate_audio_payload,
    generate_disagreement_payload,
    generate_flashcards_payload,
    generate_quiz_payload,
    generate_report_payload,
    generate_slides_payload,
    generate_table_payload,
    generate_timeline_payload,
)

router = APIRouter(prefix="/notebooks/{notebook_id}", tags=["studio"])


def get_studio_llm_router(
    settings: Settings = Depends(get_settings),
    db: Any = Depends(get_db),
) -> LLMRouter:
    """FastAPI dependency returning an LLMRouter for Studio generation (overridable in tests)."""
    return LLMRouter(settings=settings, db=db)


def get_studio_reranker() -> RerankerProtocol | None:
    """Optional reranker override for Studio context tests."""
    return None


def _doc_to_artifact(doc: dict[str, Any]) -> ArtifactOut:
    return ArtifactOut(
        id=str(doc["_id"]),
        notebook_id=str(doc["notebook_id"]),
        type=str(doc["type"]),
        cache_key=str(doc["cache_key"]),
        data=dict(doc.get("data") or {}),
        citations=[Citation(**c) for c in doc.get("citations", [])],
        created_at=doc["created_at"],
    )


@router.get("/artifacts", response_model=ArtifactListOut)
async def list_artifacts(
    notebook_id: str,
    type: str | None = Query(default=None),
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
) -> ArtifactListOut:
    """Return cached Studio artifacts for a notebook, newest first."""
    notebook = await db["notebooks"].find_one({"_id": notebook_id})
    if notebook is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    filt: dict[str, Any] = {"notebook_id": notebook_id}
    if type and type.strip():
        filt["type"] = type.strip().lower()

    cursor = db["artifacts"].find(filt).sort("created_at", DESCENDING)
    docs = await cursor.to_list(length=None)
    return ArtifactListOut(artifacts=[_doc_to_artifact(d) for d in docs])


_SUPPORTED_STUDIO_TYPES = {
    "mindmap",
    "report",
    "flashcards",
    "quiz",
    "table",
    "disagreement",
    "timeline",
    "slides",
    "audio",
}


@router.post("/studio/{studio_type}", response_model=ArtifactOut)
async def generate_studio_artifact(
    notebook_id: str,
    studio_type: StudioOutputType,
    payload: StudioRequest,
    _: str = Depends(verify_app_token),
    db: Any = Depends(get_db),
    settings: Settings = Depends(get_settings),
    llm_router: LLMRouter = Depends(get_studio_llm_router),
    reranker: RerankerProtocol | None = Depends(get_studio_reranker),
) -> ArtifactOut:
    """Generate (or return cached) Studio artifact scoped by source_ids and page_ranges."""
    notebook = await db["notebooks"].find_one({"_id": notebook_id})
    if notebook is None:
        raise WorkspaceError(404, "not_found", f"Notebook '{notebook_id}' not found.")

    if studio_type not in _SUPPORTED_STUDIO_TYPES:
        raise WorkspaceError(
            400,
            "bad_input",
            f"Studio output '{studio_type}' unlocks in Phase 13.",
        )

    # Check deterministic cache before invoking reranker or LLM
    cache_key, _active_sources, _ranges = await prepare_studio_scope(
        db=db,
        notebook_id=notebook_id,
        studio_type=studio_type,
        source_ids=payload.source_ids,
        page_ranges=payload.page_ranges,
        instruction=payload.instruction,
        report_kind=payload.report_kind,
    )
    cached = await db["artifacts"].find_one(
        {"notebook_id": notebook_id, "type": studio_type, "cache_key": cache_key}
    )
    if cached is not None:
        return _doc_to_artifact(cached)

    context = await build_studio_context(
        db=db,
        settings=settings,
        notebook_id=notebook_id,
        studio_type=studio_type,
        source_ids=payload.source_ids,
        page_ranges=payload.page_ranges,
        instruction=payload.instruction,
        report_kind=payload.report_kind,
        reranker=reranker,
    )

    if studio_type == "mindmap":
        output_model = await generate_mindmap_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "report":
        output_model = await generate_report_payload(
            context=context,
            report_kind=payload.report_kind,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "flashcards":
        output_model = await generate_flashcards_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "quiz":
        output_model = await generate_quiz_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "disagreement":
        output_model = await generate_disagreement_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "timeline":
        output_model = await generate_timeline_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "audio":
        output_model = await generate_audio_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    elif studio_type == "slides":
        output_model = await generate_slides_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )
    else:
        output_model = await generate_table_payload(
            context=context,
            instruction=payload.instruction,
            llm_router=llm_router,
        )

    doc = {
        "_id": str(uuid4()),
        "notebook_id": notebook_id,
        "type": studio_type,
        "cache_key": context.cache_key,
        "data": output_model.model_dump(),
        "citations": [c.model_dump() for c in context.citations],
        "created_at": utc_now(),
    }
    await db["artifacts"].insert_one(doc)
    return _doc_to_artifact(doc)
