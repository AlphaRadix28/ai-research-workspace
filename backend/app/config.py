"""Centralized environment-driven configuration with lazy service validation."""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import re
from typing import Literal, Mapping

from dotenv import dotenv_values
from pydantic import BaseModel, Field, field_validator

ProviderName = Literal["gemini", "nvidia", "groq"]
ThinkingLevel = Literal["low", "medium", "high"]

_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VALID_PROVIDERS: set[str] = {"gemini", "nvidia", "groq"}
_DEFAULT_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


class ChainEntry(BaseModel):
    """Single provider:model routing entry."""

    provider: ProviderName
    model: str


class ModelLimit(BaseModel):
    """Per-model rate limit triplet (0 means unlimited)."""

    rpm: int = Field(ge=0)
    tpm: int = Field(ge=0)
    rpd: int = Field(ge=0)


def expand_env_vars(value: str, lookup: Mapping[str, str]) -> str:
    """Expand ${VAR} placeholders using lookup, replacing missing vars with ''."""
    expanded = value
    for _ in range(3):
        next_val = _ENV_VAR_PATTERN.sub(
            lambda m: lookup.get(m.group(1), ""),
            expanded,
        )
        if next_val == expanded:
            break
        expanded = next_val
    return expanded


def parse_chain(raw: str) -> list[ChainEntry]:
    """Parse provider:model comma list, dropping entries with empty models."""
    entries: list[ChainEntry] = []
    for raw_item in raw.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Invalid chain entry '{item}': expected 'provider:model'.")
        provider, model = item.split(":", 1)
        provider = provider.strip().lower()
        model = model.strip()
        if provider not in _VALID_PROVIDERS:
            raise ValueError(
                f"Unsupported provider '{provider}' in chain entry '{item}'."
            )
        if not model:
            continue
        entries.append(ChainEntry(provider=provider, model=model))  # type: ignore[arg-type]
    return entries


def parse_model_limits(raw: str) -> dict[str, ModelLimit]:
    """Parse 'model:RPM/TPM/RPD,...' using rsplit(':', 1) to support colons in IDs."""
    limits: dict[str, ModelLimit] = {}
    for raw_item in raw.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(
                f"Invalid MODEL_LIMITS entry '{item}': expected 'model:RPM/TPM/RPD'."
            )
        model, triplet = item.rsplit(":", 1)
        model = model.strip()
        parts = [p.strip() for p in triplet.split("/")]
        if len(parts) != 3:
            raise ValueError(
                f"Invalid limit triplet '{triplet}' for '{model}': expected RPM/TPM/RPD."
            )
        rpm, tpm, rpd = (int(parts[0]), int(parts[1]), int(parts[2]))
        limits[model] = ModelLimit(rpm=rpm, tpm=tpm, rpd=rpd)
    return limits


def parse_model_context(raw: str) -> dict[str, int]:
    """Parse 'model:tokens,...' using rsplit(':', 1)."""
    contexts: dict[str, int] = {}
    for raw_item in raw.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(
                f"Invalid MODEL_CONTEXT entry '{item}': expected 'model:tokens'."
            )
        model, tokens = item.rsplit(":", 1)
        contexts[model.strip()] = int(tokens.strip())
    return contexts


def _missing_error(vars_needed: list[str], service: str) -> RuntimeError:
    missing = ", ".join(vars_needed)
    return RuntimeError(f"Missing required environment variable(s) for {service}: {missing}")


class Settings(BaseModel):
    """Application settings loaded from .env and environment variables."""

    # Auth & Hosting
    app_token: str = ""
    frontend_url: str = "http://localhost:5173"

    # Database & Storage (validated lazily)
    mongodb_uri: str = ""
    mongodb_db: str = "research_workspace"
    r2_endpoint: str = ""
    r2_bucket: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""

    # API Keys (validated lazily)
    gemini_api_key: str = ""
    nvidia_api_key: str = ""
    groq_api_key: str = ""
    tavily_api_key: str = ""
    jina_api_key: str = ""
    stackexchange_key: str = ""

    # External Base URLs
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    jina_base_url: str = "https://r.jina.ai"
    hn_base_url: str = "https://hn.algolia.com/api/v1"
    stackexchange_base_url: str = "https://api.stackexchange.com/2.3"
    arxiv_base_url: str = "https://export.arxiv.org/api/query"

    # Model Routing & Chains
    nvidia_smart: str = ""
    nvidia_fast: str = ""
    chain_research_raw: str = (
        "nvidia:${NVIDIA_SMART},gemini:gemini-4-hydrogen,"
        "gemini:gemini-3.8-flash,gemini:gemini-3.5-flash-lite,groq:openai/gpt-oss-120b"
    )
    chain_fast_raw: str = (
        "gemini:gemini-3.5-flash-lite,nvidia:${NVIDIA_FAST},groq:openai/gpt-oss-120b"
    )
    chain_studio_raw: str = (
        "nvidia:${NVIDIA_SMART},gemini:gemini-4-hydrogen,gemini:gemini-3.5-flash-lite"
    )
    thinking_level_research: ThinkingLevel = "high"
    thinking_level_fast: ThinkingLevel = "low"
    thinking_level_studio: ThinkingLevel = "low"

    # Rate Limits & Context
    model_limits_raw: str = (
        "gemini-4-hydrogen:5/250000/20,gemini-3.8-flash:5/250000/20,"
        "gemini-3.5-flash-lite:10/250000/500,openai/gpt-oss-120b:10/8000/100"
    )
    nvidia_rpm: int = Field(default=35, ge=0)
    model_context_raw: str = "default:128000,openai/gpt-oss-120b:6000"
    llm_queue_wait_sec: int = Field(default=10, ge=0)
    cooldown_sec: int = Field(default=120, ge=0)
    groq_max_input_tokens: int = Field(default=4500, ge=1)
    studio_max_input_tokens: int = Field(default=120000, ge=1)

    # Local Embeddings & Reranking
    embed_model: str = "BAAI/bge-small-en-v1.5"
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    embed_batch_size: int = Field(default=64, ge=1)
    chunk_tokens: int = Field(default=450, ge=1)
    chunk_overlap: int = Field(default=60, ge=0)

    # Uploads & Worker Ingestion
    session_max_bytes: int = Field(default=1073741824, ge=1)
    upload_part_mb: int = Field(default=16, ge=5)
    ingest_batch_pages: int = Field(default=25, ge=1)
    max_unzipped_bytes: int = Field(default=2147483648, ge=1)
    index_probe_timeout_sec: int = Field(default=90, ge=1)
    ocr_min_chars: int = Field(default=50, ge=0)
    ocr_dpi: int = Field(default=200, ge=72)
    ocr_langs: str = "eng"
    whisper_model: str = "small"

    # Retrieval & Fetchers
    retrieval_top_k: int = Field(default=20, ge=1)
    rerank_candidates: int = Field(default=60, ge=1)
    rrf_k: int = Field(default=60, ge=1)
    max_chunks_per_source: int = Field(default=4, ge=1)
    max_new_chunks: int = Field(default=80, ge=1)
    max_page_chars: int = Field(default=12000, ge=100)
    tavily_max_searches: int = Field(default=2, ge=0)
    fetch_timeout_sec: int = Field(default=10, ge=1)
    arxiv_min_interval_sec: int = Field(default=3, ge=1)
    history_turns: int = Field(default=6, ge=0)

    # TTL Policies
    url_cache_ttl_hours: int = Field(default=24, ge=1)
    eph_chunk_ttl_days: int = Field(default=7, ge=1)
    embed_cache_ttl_days: int = Field(default=30, ge=1)

    @field_validator("thinking_level_research", "thinking_level_fast", "thinking_level_studio", mode="before")
    @classmethod
    def _reject_minimal_thinking(cls, v: object) -> object:
        if isinstance(v, str) and v.strip().lower() == "minimal":
            raise ValueError("thinking_level cannot be 'minimal'; use 'low', 'medium', or 'high'.")
        return v.strip().lower() if isinstance(v, str) else v

    @property
    def chain_research(self) -> list[ChainEntry]:
        return parse_chain(self.chain_research_raw)

    @property
    def chain_fast(self) -> list[ChainEntry]:
        return parse_chain(self.chain_fast_raw)

    @property
    def chain_studio(self) -> list[ChainEntry]:
        return parse_chain(self.chain_studio_raw)

    @property
    def model_limits(self) -> dict[str, ModelLimit]:
        return parse_model_limits(self.model_limits_raw)

    @property
    def model_context(self) -> dict[str, int]:
        return parse_model_context(self.model_context_raw)

    def require_app_token(self) -> str:
        if not self.app_token:
            raise _missing_error(["APP_TOKEN"], "API authentication")
        return self.app_token

    def require_mongo(self) -> tuple[str, str]:
        if not self.mongodb_uri:
            raise _missing_error(["MONGODB_URI"], "MongoDB Atlas")
        return self.mongodb_uri, self.mongodb_db

    def require_r2(self) -> tuple[str, str, str, str]:
        missing = [
            name
            for name, val in [
                ("R2_ENDPOINT", self.r2_endpoint),
                ("R2_BUCKET", self.r2_bucket),
                ("R2_ACCESS_KEY_ID", self.r2_access_key_id),
                ("R2_SECRET_ACCESS_KEY", self.r2_secret_access_key),
            ]
            if not val
        ]
        if missing:
            raise _missing_error(missing, "Cloudflare R2")
        return (
            self.r2_endpoint,
            self.r2_bucket,
            self.r2_access_key_id,
            self.r2_secret_access_key,
        )

    def require_nvidia(self) -> tuple[str, str]:
        if not self.nvidia_api_key:
            raise _missing_error(["NVIDIA_API_KEY"], "NVIDIA NIM API")
        return self.nvidia_api_key, self.nvidia_base_url.rstrip("/")

    def require_gemini(self) -> str:
        if not self.gemini_api_key:
            raise _missing_error(["GEMINI_API_KEY"], "Gemini API")
        return self.gemini_api_key

    def require_groq(self) -> tuple[str, str]:
        if not self.groq_api_key:
            raise _missing_error(["GROQ_API_KEY"], "Groq API")
        return self.groq_api_key, self.groq_base_url.rstrip("/")

    def require_tavily(self) -> str:
        if not self.tavily_api_key:
            raise _missing_error(["TAVILY_API_KEY"], "Tavily Search")
        return self.tavily_api_key


_ENV_TO_FIELD: dict[str, str] = {
    "APP_TOKEN": "app_token",
    "FRONTEND_URL": "frontend_url",
    "MONGODB_URI": "mongodb_uri",
    "MONGODB_DB": "mongodb_db",
    "R2_ENDPOINT": "r2_endpoint",
    "R2_BUCKET": "r2_bucket",
    "R2_ACCESS_KEY_ID": "r2_access_key_id",
    "R2_SECRET_ACCESS_KEY": "r2_secret_access_key",
    "GEMINI_API_KEY": "gemini_api_key",
    "NVIDIA_API_KEY": "nvidia_api_key",
    "GROQ_API_KEY": "groq_api_key",
    "TAVILY_API_KEY": "tavily_api_key",
    "JINA_API_KEY": "jina_api_key",
    "STACKEXCHANGE_KEY": "stackexchange_key",
    "NVIDIA_BASE_URL": "nvidia_base_url",
    "GROQ_BASE_URL": "groq_base_url",
    "JINA_BASE_URL": "jina_base_url",
    "HN_BASE_URL": "hn_base_url",
    "STACKEXCHANGE_BASE_URL": "stackexchange_base_url",
    "ARXIV_BASE_URL": "arxiv_base_url",
    "NVIDIA_SMART": "nvidia_smart",
    "NVIDIA_FAST": "nvidia_fast",
    "CHAIN_RESEARCH": "chain_research_raw",
    "CHAIN_FAST": "chain_fast_raw",
    "CHAIN_STUDIO": "chain_studio_raw",
    "THINKING_LEVEL_RESEARCH": "thinking_level_research",
    "THINKING_LEVEL_FAST": "thinking_level_fast",
    "THINKING_LEVEL_STUDIO": "thinking_level_studio",
    "MODEL_LIMITS": "model_limits_raw",
    "NVIDIA_RPM": "nvidia_rpm",
    "MODEL_CONTEXT": "model_context_raw",
    "LLM_QUEUE_WAIT_SEC": "llm_queue_wait_sec",
    "COOLDOWN_SEC": "cooldown_sec",
    "GROQ_MAX_INPUT_TOKENS": "groq_max_input_tokens",
    "STUDIO_MAX_INPUT_TOKENS": "studio_max_input_tokens",
    "EMBED_MODEL": "embed_model",
    "RERANK_MODEL": "rerank_model",
    "EMBED_BATCH_SIZE": "embed_batch_size",
    "CHUNK_TOKENS": "chunk_tokens",
    "CHUNK_OVERLAP": "chunk_overlap",
    "SESSION_MAX_BYTES": "session_max_bytes",
    "UPLOAD_PART_MB": "upload_part_mb",
    "INGEST_BATCH_PAGES": "ingest_batch_pages",
    "MAX_UNZIPPED_BYTES": "max_unzipped_bytes",
    "INDEX_PROBE_TIMEOUT_SEC": "index_probe_timeout_sec",
    "OCR_MIN_CHARS": "ocr_min_chars",
    "OCR_DPI": "ocr_dpi",
    "OCR_LANGS": "ocr_langs",
    "WHISPER_MODEL": "whisper_model",
    "RETRIEVAL_TOP_K": "retrieval_top_k",
    "RERANK_CANDIDATES": "rerank_candidates",
    "RRF_K": "rrf_k",
    "MAX_CHUNKS_PER_SOURCE": "max_chunks_per_source",
    "MAX_NEW_CHUNKS": "max_new_chunks",
    "MAX_PAGE_CHARS": "max_page_chars",
    "TAVILY_MAX_SEARCHES": "tavily_max_searches",
    "FETCH_TIMEOUT_SEC": "fetch_timeout_sec",
    "ARXIV_MIN_INTERVAL_SEC": "arxiv_min_interval_sec",
    "HISTORY_TURNS": "history_turns",
    "URL_CACHE_TTL_HOURS": "url_cache_ttl_hours",
    "EPH_CHUNK_TTL_DAYS": "eph_chunk_ttl_days",
    "EMBED_CACHE_TTL_DAYS": "embed_cache_ttl_days",
}


def load_settings(
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Load settings from optional .env file and environment, expanding ${VAR}."""
    target_env = env_file if env_file is not None else _DEFAULT_ENV_PATH
    file_vals: dict[str, str] = {}
    if target_env.exists():
        raw_file = dotenv_values(target_env)
        file_vals = {k: v for k, v in raw_file.items() if k and v is not None}

    active_env = dict(os.environ if environ is None else environ)
    merged: dict[str, str] = {**file_vals, **active_env}

    kwargs: dict[str, object] = {}
    for env_key, field_name in _ENV_TO_FIELD.items():
        if env_key in merged:
            kwargs[field_name] = expand_env_vars(merged[env_key], merged)

    # Also expand default CHAIN_* values if not explicitly overridden in .env/env
    for raw_key in ("chain_research_raw", "chain_fast_raw", "chain_studio_raw"):
        if raw_key not in kwargs:
            default_val = Settings.model_fields[raw_key].default
            if isinstance(default_val, str):
                kwargs[raw_key] = expand_env_vars(default_val, merged)

    settings = Settings(**kwargs)
    # Validate parsed formats eagerly so malformed env strings fail immediately
    _ = settings.chain_research
    _ = settings.chain_fast
    _ = settings.chain_studio
    _ = settings.model_limits
    _ = settings.model_context
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return load_settings()
