"""FastAPI entrypoint for the AI Research Workspace (Phase 1 baseline)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    app = FastAPI(title="AI Research Workspace API", version="0.1.0")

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

    @app.get("/health")
    async def health() -> dict[str, object]:
        """Unauthenticated liveness probe; requires no MongoDB or R2 config."""
        return {
            "status": "ok",
            "service": "api",
            "phase": 1,
            "chains": {
                "research": [f"{e.provider}:{e.model}" for e in cfg.chain_research],
                "fast": [f"{e.provider}:{e.model}" for e in cfg.chain_fast],
                "studio": [f"{e.provider}:{e.model}" for e in cfg.chain_studio],
            },
        }

    return app


app = create_app()
