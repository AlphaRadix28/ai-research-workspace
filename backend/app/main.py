"""FastAPI entrypoint for the AI Research Workspace (Phase 10)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.db import close_mongo, init_mongo
from app.routes.notebooks import router as notebooks_router
from app.routes.research import router as research_router
from app.routes.sources import router as sources_router
from app.routes.studio import router as studio_router
from app.routes.uploads import router as uploads_router
from app.schemas import ErrorResponse, WorkspaceError


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        await init_mongo(application, cfg)
        try:
            yield
        finally:
            await close_mongo(application)

    app = FastAPI(title="AI Research Workspace API", version="0.10.0", lifespan=lifespan)

    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: cfg

    origin_base = (cfg.frontend_url or "http://localhost:5173").rstrip("/")
    allowed_origins = {origin_base}
    if origin_base.startswith("http://localhost"):
        allowed_origins.add(origin_base.replace("localhost", "127.0.0.1"))

    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(origin for origin in allowed_origins if origin),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(WorkspaceError)
    async def handle_workspace_error(
        _request: Request, exc: WorkspaceError
    ) -> JSONResponse:
        payload = ErrorResponse(
            code=exc.code,
            message=exc.message,
            retry_after=exc.retry_after,
        )
        headers = (
            {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=payload.model_dump(exclude_none=True),
            headers=headers,
        )

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        """Unauthenticated liveness probe; requires no MongoDB or R2 config."""
        mongo_ready = getattr(request.app.state, "db", None) is not None
        return {
            "status": "ok",
            "service": "api",
            "phase": 10,
            "mongo": "connected" if mongo_ready else "unconfigured",
            "chains": {
                "research": [f"{e.provider}:{e.model}" for e in cfg.chain_research],
                "fast": [f"{e.provider}:{e.model}" for e in cfg.chain_fast],
                "studio": [f"{e.provider}:{e.model}" for e in cfg.chain_studio],
            },
        }

    app.include_router(notebooks_router)
    app.include_router(uploads_router)
    app.include_router(sources_router)
    app.include_router(research_router)
    app.include_router(studio_router)
    return app


app = create_app()
