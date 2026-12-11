"""Single-process AsyncMongoClient lifecycle and standard/TTL/unique index definitions."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Depends, Request
from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.operations import SearchIndexModel

from app.config import Settings, get_settings
from app.schemas import WorkspaceError

logger = logging.getLogger("workspace.db")

CHUNKS_VECTOR_INDEX_NAME = "chunks_vector"
CHUNKS_TEXT_INDEX_NAME = "chunks_text"


def atlas_search_index_models() -> list[SearchIndexModel]:
    """Return the two Atlas Search/Vector index definitions (within free limit 3)."""
    vector_model = SearchIndexModel(
        name=CHUNKS_VECTOR_INDEX_NAME,
        type="vectorSearch",
        definition={
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": 384,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "notebook_id"},
                {"type": "filter", "path": "source_id"},
                {"type": "filter", "path": "source_type"},
                {"type": "filter", "path": "is_ephemeral"},
            ]
        },
    )
    text_model = SearchIndexModel(
        name=CHUNKS_TEXT_INDEX_NAME,
        type="search",
        definition={
            "mappings": {
                "dynamic": False,
                "fields": {
                    "text": {"type": "string"},
                    "notebook_id": {"type": "token"},
                    "source_id": {"type": "token"},
                    "source_type": {"type": "token"},
                    "is_ephemeral": {"type": "boolean"},
                },
            }
        },
    )
    return [vector_model, text_model]


async def ensure_standard_indexes(db: Any) -> None:
    """Create standard, unique, and TTL indexes idempotently."""
    await db["notebooks"].create_index(
        [("created_at", DESCENDING)], name="idx_notebooks_created"
    )
    await db["uploads"].create_index(
        [("notebook_id", ASCENDING), ("session_id", ASCENDING)],
        name="idx_uploads_notebook_session",
    )
    await db["sources"].create_index(
        [("notebook_id", ASCENDING), ("status", ASCENDING)],
        name="idx_sources_notebook_status",
    )
    await db["jobs"].create_index(
        [("state", ASCENDING), ("lease_until", ASCENDING)],
        name="idx_jobs_state_lease",
    )
    await db["jobs"].create_index(
        [("source_id", ASCENDING)],
        name="idx_jobs_source",
    )
    await db["chunks"].create_index(
        [("source_id", ASCENDING), ("locator_key", ASCENDING), ("text_hash", ASCENDING)],
        unique=True,
        name="uniq_chunks_source_locator_hash",
    )
    await db["chunks"].create_index(
        [("notebook_id", ASCENDING), ("source_id", ASCENDING)],
        name="idx_chunks_notebook_source",
    )
    await db["chunks"].create_index(
        [("expires_at", ASCENDING)],
        expireAfterSeconds=0,
        name="ttl_chunks_expires_at",
    )
    await db["messages"].create_index(
        [("notebook_id", ASCENDING), ("created_at", ASCENDING)],
        name="idx_messages_notebook_created",
    )
    await db["artifacts"].create_index(
        [("notebook_id", ASCENDING), ("type", ASCENDING), ("cache_key", ASCENDING)],
        name="idx_artifacts_lookup",
    )
    await db["usage"].create_index(
        [("model", ASCENDING), ("date", ASCENDING)],
        unique=True,
        name="uniq_usage_model_date",
    )
    await db["url_cache"].create_index(
        [("url_hash", ASCENDING)],
        unique=True,
        name="uniq_url_cache_hash",
    )
    await db["url_cache"].create_index(
        [("expires_at", ASCENDING)],
        expireAfterSeconds=0,
        name="ttl_url_cache_expires_at",
    )
    await db["embedding_cache"].create_index(
        [("text_hash", ASCENDING), ("model", ASCENDING)],
        unique=True,
        name="uniq_embedding_cache_hash_model",
    )
    await db["embedding_cache"].create_index(
        [("expires_at", ASCENDING)],
        expireAfterSeconds=0,
        name="ttl_embedding_cache_expires_at",
    )


async def ensure_atlas_search_indexes(db: Any) -> dict[str, str]:
    """Create missing Atlas Search / Vector Search indexes on the chunks collection."""
    # Ensure collection exists before calling list_search_indexes / create_search_index
    existing_collections = await db.list_collection_names()
    if "chunks" not in existing_collections:
        await db.create_collection("chunks")

    chunks = db["chunks"]
    existing_cursor = await chunks.list_search_indexes()
    existing_docs = await existing_cursor.to_list(length=None)
    existing_by_name = {doc["name"]: doc for doc in existing_docs if "name" in doc}

    statuses: dict[str, str] = {}
    for model in atlas_search_index_models():
        name = model.document["name"]
        if name in existing_by_name:
            statuses[name] = str(existing_by_name[name].get("status", "EXISTS"))
        else:
            await chunks.create_search_index(model=model)
            statuses[name] = "CREATED"
    return statuses


async def init_mongo(app: Any, settings: Settings) -> None:
    """Connect single AsyncMongoClient in lifespan if MONGODB_URI is set."""
    app.state.mongo_client = None
    app.state.db = None

    if not settings.mongodb_uri:
        logger.info("MONGODB_URI not configured; skipping Atlas connection at startup.")
        return

    client: AsyncMongoClient = AsyncMongoClient(settings.mongodb_uri, tz_aware=True)
    db = client[settings.mongodb_db]
    await client.admin.command("ping")
    await ensure_standard_indexes(db)
    app.state.mongo_client = client
    app.state.db = db
    logger.info("Connected to MongoDB Atlas database '%s'.", settings.mongodb_db)


async def close_mongo(app: Any) -> None:
    """Close single AsyncMongoClient on application shutdown."""
    client: AsyncMongoClient | None = getattr(app.state, "mongo_client", None)
    if client is not None:
        await client.close()
        app.state.mongo_client = None
        app.state.db = None
        logger.info("Closed MongoDB Atlas client.")


async def get_db(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Any:
    """FastAPI dependency returning active database handle or failing lazily."""
    db = getattr(request.app.state, "db", None)
    if db is not None:
        return db

    try:
        uri, db_name = settings.require_mongo()
    except RuntimeError as exc:
        raise WorkspaceError(503, "bad_input", str(exc)) from exc

    # Lazy fallback if MONGODB_URI was injected after startup
    client: AsyncMongoClient = AsyncMongoClient(uri, tz_aware=True)
    await client.admin.command("ping")
    db = client[db_name]
    await ensure_standard_indexes(db)
    request.app.state.mongo_client = client
    request.app.state.db = db
    return db
