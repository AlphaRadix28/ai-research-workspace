"""Multi-provider LLM router, rate limiter, persistent daily usage, and fallback chains."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import math
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Protocol, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError

from app.config import ChainEntry, ModelLimit, ProviderName, Settings, ThinkingLevel
from app.schemas import WorkspaceError, utc_now

logger = logging.getLogger("workspace.llm")

LLMMode = Literal["research", "optimised", "fast", "studio"]
TModel = TypeVar("TModel", bound=BaseModel)

_PACIFIC_TZ = ZoneInfo("America/Los_Angeles")
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({404, 408, 429, 500, 502, 503, 504})


class LLMMessage(BaseModel):
    """Normalized chat message passed to LLM adapters."""

    role: Literal["system", "user", "assistant"]
    content: str


class PromptSections(BaseModel):
    """Structured prompt components supporting priority-aware context trimming."""

    system_prompt: str = ""
    history: list[LLMMessage] = []
    context_blocks: list[str] = []
    user_prompt: str


class LLMResult(BaseModel):
    """Non-streaming LLM text response metadata."""

    text: str
    provider: ProviderName
    model: str
    chain_entry: str
    attempts: int = 1
    warnings: list[str] = []


class LLMStreamEvent(BaseModel):
    """Streaming event yielded by LLMRouter.stream_text."""

    type: Literal["selected", "token", "done"]
    text: str = ""
    provider: ProviderName
    model: str
    warnings: list[str] = []


class ProviderCallError(Exception):
    """Normalized provider failure before or during an LLM invocation."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        retry_after: int | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.retry_after = retry_after
        if retryable is None:
            self.retryable = status_code in _RETRYABLE_STATUS_CODES or 500 <= status_code < 600
        else:
            self.retryable = retryable


class LLMProviderProtocol(Protocol):
    """Protocol implemented by Gemini, NVIDIA NIM, and Groq provider adapters."""

    def is_configured(self, settings: Settings) -> bool:
        """Return True if required credentials exist for this provider."""
        ...

    async def generate_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        response_model: type[BaseModel] | None = None,
        temperature: float | None = None,
    ) -> str:
        """Generate a complete response string (or JSON matching response_model)."""
        ...

    def stream_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """Stream response text deltas asynchronously."""
        ...


def pacific_date_str(now: datetime | None = None) -> str:
    """Return YYYY-MM-DD in America/Los_Angeles (daily quota reset boundary)."""
    current = now or utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(_PACIFIC_TZ).strftime("%Y-%m-%d")


def estimate_tokens(text: str) -> int:
    """Estimate token count using ~4 chars/token heuristic."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def estimate_messages_tokens(messages: list[LLMMessage]) -> int:
    """Estimate total input tokens across normalized messages."""
    total = 0
    for msg in messages:
        total += estimate_tokens(msg.content) + 4
    return total


def parse_retry_after(raw: Any, *, now_dt: datetime | None = None) -> int | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into integer seconds."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = math.ceil(float(raw))
        return max(1, val) if val > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = math.ceil(float(text))
        return max(1, val) if val > 0 else None
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(text)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        current = now_dt or utc_now()
        delta = math.ceil((target - current).total_seconds())
        return max(1, delta) if delta > 0 else 1
    except Exception:
        return None


def strip_json_fences(raw: str) -> str:
    """Strip markdown ```json fences around JSON responses when present."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _truncate_text_to_tokens(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text
    suffix = "\n[truncated to fit model context]"
    if max_chars <= len(suffix) + 16:
        return text[:max_chars]
    return text[: max_chars - len(suffix)] + suffix


def get_entry_context_budget(
    settings: Settings, entry: ChainEntry, *, mode: LLMMode
) -> int:
    """Compute effective input token budget for a chain entry and mode."""
    contexts = settings.model_context
    budget = contexts.get(entry.model, contexts.get("default", 128000))
    if entry.provider == "groq":
        budget = min(budget, settings.groq_max_input_tokens)
    if mode == "studio":
        budget = min(budget, settings.studio_max_input_tokens)
    return max(64, budget)


def trim_messages_to_budget(
    prompt: list[LLMMessage] | PromptSections,
    max_input_tokens: int,
) -> list[LLMMessage]:
    """Trim history and context blocks so total input fits max_input_tokens."""
    if isinstance(prompt, PromptSections):
        system_msg = (
            [LLMMessage(role="system", content=prompt.system_prompt)]
            if prompt.system_prompt
            else []
        )
        base_tokens = estimate_messages_tokens(system_msg) + estimate_tokens(
            prompt.user_prompt
        ) + 8

        # Keep as much recent history as fits (capped to 40% of remaining budget if needed)
        remaining = max(0, max_input_tokens - base_tokens)
        kept_history: list[LLMMessage] = []
        history_tokens = 0
        history_cap = remaining if not prompt.context_blocks else max(remaining // 2, remaining - 500)
        for msg in reversed(prompt.history):
            cost = estimate_tokens(msg.content) + 4
            if history_tokens + cost <= history_cap:
                kept_history.append(msg)
                history_tokens += cost
            else:
                break
        kept_history.reverse()

        remaining_for_context = max(0, max_input_tokens - base_tokens - history_tokens)
        kept_context: list[str] = []
        for idx, block in enumerate(prompt.context_blocks):
            block_tokens = estimate_tokens(block) + 2
            if block_tokens <= remaining_for_context:
                kept_context.append(block)
                remaining_for_context -= block_tokens
            elif idx == 0 and remaining_for_context >= 64:
                kept_context.append(_truncate_text_to_tokens(block, remaining_for_context - 2))
                remaining_for_context = 0
                break
            else:
                break

        if kept_context:
            context_text = "\n\n".join(kept_context)
            user_content = f"Sources context:\n{context_text}\n\n{prompt.user_prompt}"
        else:
            user_content = prompt.user_prompt

        result = [*system_msg, *kept_history, LLMMessage(role="user", content=user_content)]
        if estimate_messages_tokens(result) > max_input_tokens:
            # Trim user content tail if system + question alone exceeded budget
            overhead = estimate_messages_tokens([*system_msg, *kept_history]) + 4
            avail = max(64, max_input_tokens - overhead)
            result[-1] = LLMMessage(
                role="user",
                content=_truncate_text_to_tokens(result[-1].content, avail),
            )
        return result

    # Plain list[LLMMessage] trimming: keep system + final message intact first
    messages = [m.model_copy() for m in prompt]
    if estimate_messages_tokens(messages) <= max_input_tokens or not messages:
        return messages

    system_msgs = [m for m in messages if m.role == "system"]
    non_system = [m for m in messages if m.role != "system"]
    while len(non_system) > 1 and estimate_messages_tokens([*system_msgs, *non_system]) > max_input_tokens:
        non_system.pop(0)

    combined = [*system_msgs, *non_system]
    if estimate_messages_tokens(combined) > max_input_tokens and non_system:
        other_tokens = estimate_messages_tokens(combined[:-1]) + 4
        avail = max(64, max_input_tokens - other_tokens)
        combined[-1] = LLMMessage(
            role=combined[-1].role,
            content=_truncate_text_to_tokens(combined[-1].content, avail),
        )
    if estimate_messages_tokens(combined) > max_input_tokens and system_msgs:
        sys_avail = max(64, max_input_tokens - 128)
        combined[0] = LLMMessage(
            role="system",
            content=_truncate_text_to_tokens(combined[0].content, sys_avail),
        )
    return combined


def resolve_rate_bucket(settings: Settings, entry: ChainEntry) -> tuple[str, ModelLimit]:
    """Resolve rate-limit bucket key and RPM/TPM/RPD limits for a chain entry."""
    limits = settings.model_limits
    if entry.model in limits:
        return entry.model, limits[entry.model]
    if entry.provider == "nvidia":
        return "nvidia:__shared__", ModelLimit(rpm=settings.nvidia_rpm, tpm=0, rpd=0)
    return entry.model, ModelLimit(rpm=0, tpm=0, rpd=0)


def _extract_headers_retry_after(exc: Exception) -> int | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers is None:
        return None
    for key in ("retry-after", "Retry-After"):
        if key in headers:
            return parse_retry_after(headers[key])
    return None


def _normalize_gemini_error(exc: Exception) -> ProviderCallError:
    from google.genai import errors as genai_errors

    if isinstance(exc, ProviderCallError):
        return exc
    if isinstance(exc, asyncio.TimeoutError | TimeoutError):
        return ProviderCallError(504, "Gemini request timed out.", retryable=True)
    if isinstance(exc, genai_errors.APIError):
        code = int(getattr(exc, "code", 0) or 500)
        retry_after = _extract_headers_retry_after(exc)
        return ProviderCallError(
            code,
            str(exc),
            retry_after=retry_after,
            retryable=code in _RETRYABLE_STATUS_CODES or 500 <= code < 600 or code in {401, 403},
        )
    return ProviderCallError(502, f"Gemini error: {exc}", retryable=True)


def _normalize_openai_error(provider_label: str, exc: Exception) -> ProviderCallError:
    import openai

    if isinstance(exc, ProviderCallError):
        return exc
    if isinstance(exc, (openai.APITimeoutError, asyncio.TimeoutError, TimeoutError)):
        return ProviderCallError(504, f"{provider_label} request timed out.", retryable=True)
    if isinstance(exc, openai.APIConnectionError):
        return ProviderCallError(503, f"{provider_label} connection error: {exc}", retryable=True)
    if isinstance(exc, openai.APIStatusError):
        code = int(getattr(exc, "status_code", 500) or 500)
        retry_after = _extract_headers_retry_after(exc)
        return ProviderCallError(
            code,
            str(exc),
            retry_after=retry_after,
            retryable=code in _RETRYABLE_STATUS_CODES or 500 <= code < 600 or code in {401, 403},
        )
    return ProviderCallError(502, f"{provider_label} error: {exc}", retryable=True)


def _messages_to_gemini_payload(
    messages: list[LLMMessage],
) -> tuple[str | None, list[Any]]:
    from google.genai import types

    sys_parts = [m.content for m in messages if m.role == "system" and m.content.strip()]
    system_instruction = "\n\n".join(sys_parts) if sys_parts else None
    contents: list[types.Content] = []
    for msg in messages:
        if msg.role == "system":
            continue
        role = "model" if msg.role == "assistant" else "user"
        contents.append(
            types.Content(role=role, parts=[types.Part.from_text(text=msg.content)])
        )
    if not contents:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text="")]))
    return system_instruction, contents


def _structured_schema_system_note(response_model: type[BaseModel]) -> str:
    schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=True)
    return (
        "Respond ONLY with valid JSON matching this exact JSON Schema (no markdown fences, no commentary):\n"
        f"{schema_json}"
    )


class GeminiProviderAdapter:
    """Adapter for Google Gemini via google-genai SDK."""

    def __init__(self) -> None:
        self._clients: dict[str, Any] = {}

    def is_configured(self, settings: Settings) -> bool:
        return bool(settings.gemini_api_key.strip())

    def _client(self, settings: Settings) -> Any:
        from google import genai

        key = settings.require_gemini()
        if key not in self._clients:
            self._clients[key] = genai.Client(api_key=key)
        return self._clients[key]

    def _build_config(
        self,
        *,
        system_instruction: str | None,
        thinking_level: ThinkingLevel | None,
        response_model: type[BaseModel] | None,
        temperature: float | None,
    ) -> Any:
        from google.genai import types

        if thinking_level is not None and str(thinking_level).lower() == "minimal":
            raise ValueError("Gemini thinking_level cannot be 'minimal'.")

        kwargs: dict[str, Any] = {}
        if system_instruction:
            kwargs["system_instruction"] = system_instruction
        if temperature is not None:
            kwargs["temperature"] = temperature
        if thinking_level is not None:
            level_enum = getattr(types.ThinkingLevel, thinking_level.upper())
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=level_enum)
        if response_model is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_schema"] = response_model
        return types.GenerateContentConfig(**kwargs)

    async def generate_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        response_model: type[BaseModel] | None = None,
        temperature: float | None = None,
    ) -> str:
        client = self._client(settings)
        system_instruction, contents = _messages_to_gemini_payload(messages)
        config = self._build_config(
            system_instruction=system_instruction,
            thinking_level=thinking_level,
            response_model=response_model,
            temperature=temperature,
        )
        try:
            response = await client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
            return getattr(response, "text", None) or ""
        except Exception as exc:
            raise _normalize_gemini_error(exc) from exc

    async def stream_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        client = self._client(settings)
        system_instruction, contents = _messages_to_gemini_payload(messages)
        config = self._build_config(
            system_instruction=system_instruction,
            thinking_level=thinking_level,
            response_model=None,
            temperature=temperature,
        )
        try:
            stream = await client.aio.models.generate_content_stream(
                model=model,
                contents=contents,
                config=config,
            )
            async for chunk in stream:
                text = getattr(chunk, "text", None)
                if text:
                    yield text
        except Exception as exc:
            raise _normalize_gemini_error(exc) from exc


class OpenAICompatProviderAdapter:
    """Adapter for OpenAI-compatible endpoints (NVIDIA NIM and Groq)."""

    def __init__(self, provider: Literal["nvidia", "groq"]) -> None:
        self.provider = provider
        self._clients: dict[tuple[str, str], Any] = {}

    def is_configured(self, settings: Settings) -> bool:
        if self.provider == "nvidia":
            return bool(settings.nvidia_api_key.strip())
        return bool(settings.groq_api_key.strip())

    def _client(self, settings: Settings) -> Any:
        from openai import AsyncOpenAI

        if self.provider == "nvidia":
            api_key, base_url = settings.require_nvidia()
        else:
            api_key, base_url = settings.require_groq()
        cache_key = (api_key, base_url)
        if cache_key not in self._clients:
            # Disable SDK-internal retries so LLMRouter controls backoff and fallback.
            self._clients[cache_key] = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                max_retries=0,
                timeout=60.0,
            )
        return self._clients[cache_key]

    def _payload_messages(
        self,
        messages: list[LLMMessage],
        response_model: type[BaseModel] | None,
    ) -> list[dict[str, str]]:
        payload = [{"role": m.role, "content": m.content} for m in messages]
        if response_model is not None:
            note = _structured_schema_system_note(response_model)
            if payload and payload[0]["role"] == "system":
                payload[0]["content"] = f"{payload[0]['content']}\n\n{note}"
            else:
                payload.insert(0, {"role": "system", "content": note})
        return payload

    async def generate_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        response_model: type[BaseModel] | None = None,
        temperature: float | None = None,
    ) -> str:
        # thinking_level is never forwarded to NVIDIA NIM or Groq.
        _ = thinking_level
        client = self._client(settings)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._payload_messages(messages, response_model),
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        if response_model is not None:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = await client.chat.completions.create(**kwargs)
            choice = response.choices[0] if response.choices else None
            content = getattr(choice.message, "content", None) if choice else None
            return content or ""
        except Exception as exc:
            raise _normalize_openai_error(self.provider.upper(), exc) from exc

    async def stream_text(
        self,
        *,
        settings: Settings,
        model: str,
        messages: list[LLMMessage],
        thinking_level: ThinkingLevel | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        # thinking_level is never forwarded to NVIDIA NIM or Groq.
        _ = thinking_level
        client = self._client(settings)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": self._payload_messages(messages, None),
            "stream": True,
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        try:
            stream = await client.chat.completions.create(**kwargs)
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                text = getattr(delta, "content", None)
                if text:
                    yield text
        except Exception as exc:
            raise _normalize_openai_error(self.provider.upper(), exc) from exc


@dataclass
class RateLimiter:
    """In-memory RPM/TPM/cooldown tracker backed by persistent Mongo daily usage."""

    settings: Settings
    db: Any = None
    now_monotonic: Callable[[], float] = time.monotonic
    now_utc: Callable[[], datetime] = utc_now
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep
    _windows: dict[str, deque[tuple[float, int]]] = field(
        default_factory=lambda: defaultdict(deque)
    )
    _cooldowns: dict[str, float] = field(default_factory=dict)
    _daily_fallback: dict[tuple[str, str], int] = field(default_factory=dict)
    _locks: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))

    @staticmethod
    def entry_key(entry: ChainEntry) -> str:
        return f"{entry.provider}:{entry.model}"

    def is_in_cooldown(self, entry: ChainEntry) -> float:
        """Return remaining cooldown seconds (0.0 if ready)."""
        key = self.entry_key(entry)
        until = self._cooldowns.get(key, 0.0)
        remaining = until - self.now_monotonic()
        if remaining <= 0:
            self._cooldowns.pop(key, None)
            return 0.0
        return remaining

    def mark_failure(self, entry: ChainEntry, retry_after: int | None = None) -> int:
        """Put failing entry on cooldown for max(COOLDOWN_SEC, retry_after)."""
        duration = max(int(self.settings.cooldown_sec), int(retry_after or 0))
        if duration > 0:
            self._cooldowns[self.entry_key(entry)] = self.now_monotonic() + float(duration)
        return max(1, duration)

    def _prune_window(self, bucket_key: str, now: float) -> deque[tuple[float, int]]:
        window = self._windows[bucket_key]
        cutoff = now - 60.0
        while window and window[0][0] <= cutoff:
            window.popleft()
        return window

    def _compute_wait(
        self, window: deque[tuple[float, int]], limit: ModelLimit, est_tokens: int, now: float
    ) -> float:
        if limit.tpm > 0 and est_tokens > limit.tpm:
            return math.inf

        wait_rpm = 0.0
        if limit.rpm > 0 and len(window) >= limit.rpm:
            wait_rpm = max(0.0, window[0][0] + 60.0 - now)

        wait_tpm = 0.0
        if limit.tpm > 0:
            total_tokens = sum(tok for _, tok in window)
            if total_tokens + est_tokens > limit.tpm:
                needed_drop = (total_tokens + est_tokens) - limit.tpm
                dropped = 0
                for ts, tok in window:
                    dropped += tok
                    if dropped >= needed_drop:
                        wait_tpm = max(0.0, ts + 60.0 - now)
                        break

        return max(wait_rpm, wait_tpm)

    async def _get_daily_count(self, model: str, date_pt: str) -> int:
        if self.db is not None:
            doc = await self.db["usage"].find_one({"model": model, "date": date_pt})
            if doc is not None:
                return int(doc.get("count", 0))
            return 0
        return self._daily_fallback.get((model, date_pt), 0)

    async def _increment_daily_count(self, model: str, date_pt: str) -> None:
        if self.db is not None:
            await self.db["usage"].update_one(
                {"model": model, "date": date_pt},
                {
                    "$setOnInsert": {
                        "_id": f"{model}:{date_pt}",
                        "model": model,
                        "date": date_pt,
                    },
                    "$inc": {"count": 1},
                },
                upsert=True,
            )
            return
        key = (model, date_pt)
        self._daily_fallback[key] = self._daily_fallback.get(key, 0) + 1

    async def acquire(
        self, entry: ChainEntry, est_tokens: int
    ) -> tuple[bool, str | None, int | None]:
        """Acquire RPM/TPM/RPD capacity, queueing up to LLM_QUEUE_WAIT_SEC if near limit."""
        cd_left = self.is_in_cooldown(entry)
        if cd_left > 0:
            return False, f"cooldown active ({math.ceil(cd_left)}s remaining)", math.ceil(cd_left)

        bucket_key, limit = resolve_rate_bucket(self.settings, entry)
        lock = self._locks[bucket_key]
        waited = 0.0
        max_wait = float(self.settings.llm_queue_wait_sec)

        while True:
            async with lock:
                now = self.now_monotonic()
                date_pt = pacific_date_str(self.now_utc())
                if limit.rpd > 0:
                    daily_count = await self._get_daily_count(entry.model, date_pt)
                    if daily_count >= limit.rpd:
                        return False, f"daily RPD limit reached ({daily_count}/{limit.rpd})", None

                window = self._prune_window(bucket_key, now)
                wait_needed = self._compute_wait(window, limit, est_tokens, now)
                if wait_needed <= 0.0:
                    window.append((now, est_tokens))
                    if limit.rpd > 0:
                        await self._increment_daily_count(entry.model, date_pt)
                    return True, None, None

                if math.isinf(wait_needed) or waited + wait_needed > max_wait:
                    return (
                        False,
                        (
                            f"bucket '{bucket_key}' wait exceeds LLM_QUEUE_WAIT_SEC"
                            if not math.isinf(wait_needed)
                            else f"prompt ({est_tokens} tok) exceeds TPM ({limit.tpm})"
                        ),
                        math.ceil(wait_needed) if not math.isinf(wait_needed) else None,
                    )

            await self.sleep_fn(wait_needed)
            waited += wait_needed


def has_any_configured_provider(settings: Settings) -> bool:
    """Return True if at least one LLM provider API key is configured."""
    return bool(
        settings.gemini_api_key.strip()
        or settings.nvidia_api_key.strip()
        or settings.groq_api_key.strip()
    )


class LLMRouter:
    """Chain-based LLM router with rate limits, cooldowns, context budgets, and fallback."""

    def __init__(
        self,
        settings: Settings,
        *,
        db: Any = None,
        rate_limiter: RateLimiter | None = None,
        providers: dict[ProviderName, LLMProviderProtocol] | None = None,
        backoff_sec: float = 0.05,
    ) -> None:
        self.settings = settings
        self.db = db
        self.backoff_sec = max(0.0, backoff_sec)
        self.rate_limiter = rate_limiter or RateLimiter(settings=settings, db=db)
        self.providers: dict[ProviderName, LLMProviderProtocol] = providers or {
            "gemini": GeminiProviderAdapter(),
            "nvidia": OpenAICompatProviderAdapter("nvidia"),
            "groq": OpenAICompatProviderAdapter("groq"),
        }

    def select_chain(self, mode: LLMMode) -> tuple[list[ChainEntry], ThinkingLevel]:
        """Return candidate ChainEntry list and thinking_level for the requested mode."""
        if mode == "research":
            entries = list(self.settings.chain_research)
            thinking = self.settings.thinking_level_research
        elif mode == "studio":
            # Groq is never used for Studio outputs.
            entries = [e for e in self.settings.chain_studio if e.provider != "groq"]
            thinking = self.settings.thinking_level_studio
        else:
            entries = list(self.settings.chain_fast)
            thinking = self.settings.thinking_level_fast
        return entries, thinking

    def _raise_all_failed(
        self,
        warnings: list[str],
        retry_after_candidates: list[int],
    ) -> WorkspaceError:
        retry_after = min(retry_after_candidates) if retry_after_candidates else None
        summary = "; ".join(warnings[-3:]) if warnings else "No LLM providers available."
        return WorkspaceError(
            status_code=429,
            code="rate_limited",
            message=f"All LLM providers are temporarily unavailable: {summary}",
            retry_after=retry_after,
        )

    async def generate_text(
        self,
        prompt: list[LLMMessage] | PromptSections,
        *,
        mode: LLMMode = "fast",
        temperature: float | None = None,
    ) -> LLMResult:
        """Generate complete text via ordered fallback chain."""
        entries, thinking_level = self.select_chain(mode)
        warnings: list[str] = []
        retry_afters: list[int] = []
        attempts = 0

        for entry in entries:
            adapter = self.providers.get(entry.provider)
            if adapter is None or not adapter.is_configured(self.settings):
                warnings.append(f"{entry.provider}:{entry.model} skipped (unconfigured)")
                continue

            budget = get_entry_context_budget(self.settings, entry, mode=mode)
            trimmed = trim_messages_to_budget(prompt, budget)
            est_tokens = estimate_messages_tokens(trimmed)

            ok, reason, wait_hint = await self.rate_limiter.acquire(entry, est_tokens)
            if not ok:
                warnings.append(f"{entry.provider}:{entry.model} skipped ({reason})")
                if wait_hint is not None:
                    retry_afters.append(wait_hint)
                continue

            attempts += 1
            active_thinking = thinking_level if entry.provider == "gemini" else None
            try:
                text = await adapter.generate_text(
                    settings=self.settings,
                    model=entry.model,
                    messages=trimmed,
                    thinking_level=active_thinking,
                    response_model=None,
                    temperature=temperature,
                )
                return LLMResult(
                    text=text,
                    provider=entry.provider,
                    model=entry.model,
                    chain_entry=f"{entry.provider}:{entry.model}",
                    attempts=attempts,
                    warnings=warnings,
                )
            except ProviderCallError as err:
                cooldown_used = self.rate_limiter.mark_failure(entry, err.retry_after)
                retry_afters.append(err.retry_after or cooldown_used)
                warnings.append(
                    f"{entry.provider}:{entry.model} failed ({err.status_code}): {err.message[:160]}"
                )
                if not err.retryable:
                    raise
                if self.backoff_sec > 0:
                    await self.rate_limiter.sleep_fn(self.backoff_sec)

        raise self._raise_all_failed(warnings, retry_afters)

    async def generate_structured(
        self,
        prompt: list[LLMMessage] | PromptSections,
        *,
        response_model: type[TModel],
        mode: LLMMode = "fast",
        temperature: float | None = None,
    ) -> tuple[TModel, LLMResult]:
        """Generate and validate Pydantic output (response_schema on Gemini; JSON+1 retry elsewhere)."""
        entries, thinking_level = self.select_chain(mode)
        warnings: list[str] = []
        retry_afters: list[int] = []
        attempts = 0

        for entry in entries:
            adapter = self.providers.get(entry.provider)
            if adapter is None or not adapter.is_configured(self.settings):
                warnings.append(f"{entry.provider}:{entry.model} skipped (unconfigured)")
                continue

            budget = get_entry_context_budget(self.settings, entry, mode=mode)
            trimmed = trim_messages_to_budget(prompt, budget)
            est_tokens = estimate_messages_tokens(trimmed)

            ok, reason, wait_hint = await self.rate_limiter.acquire(entry, est_tokens)
            if not ok:
                warnings.append(f"{entry.provider}:{entry.model} skipped ({reason})")
                if wait_hint is not None:
                    retry_afters.append(wait_hint)
                continue

            attempts += 1
            active_thinking = thinking_level if entry.provider == "gemini" else None
            try:
                raw_text = await adapter.generate_text(
                    settings=self.settings,
                    model=entry.model,
                    messages=trimmed,
                    thinking_level=active_thinking,
                    response_model=response_model,
                    temperature=temperature,
                )
                try:
                    parsed = response_model.model_validate_json(strip_json_fences(raw_text))
                except (ValidationError, ValueError) as val_err:
                    # One corrective retry on the same model before falling back
                    correction = LLMMessage(
                        role="user",
                        content=(
                            f"Your previous JSON failed validation: {val_err}\n"
                            "Output ONLY valid JSON conforming strictly to the schema."
                        ),
                    )
                    retry_messages = trim_messages_to_budget(
                        [*trimmed, LLMMessage(role="assistant", content=raw_text), correction],
                        budget,
                    )
                    raw_retry = await adapter.generate_text(
                        settings=self.settings,
                        model=entry.model,
                        messages=retry_messages,
                        thinking_level=active_thinking,
                        response_model=response_model,
                        temperature=temperature,
                    )
                    try:
                        parsed = response_model.model_validate_json(strip_json_fences(raw_retry))
                    except (ValidationError, ValueError) as retry_err:
                        raise ProviderCallError(
                            502,
                            f"Structured output validation failed after retry: {retry_err}",
                            retryable=True,
                        ) from retry_err

                meta = LLMResult(
                    text=raw_text,
                    provider=entry.provider,
                    model=entry.model,
                    chain_entry=f"{entry.provider}:{entry.model}",
                    attempts=attempts,
                    warnings=warnings,
                )
                return parsed, meta
            except ProviderCallError as err:
                cooldown_used = self.rate_limiter.mark_failure(entry, err.retry_after)
                retry_afters.append(err.retry_after or cooldown_used)
                warnings.append(
                    f"{entry.provider}:{entry.model} failed ({err.status_code}): {err.message[:160]}"
                )
                if not err.retryable:
                    raise
                if self.backoff_sec > 0:
                    await self.rate_limiter.sleep_fn(self.backoff_sec)

        raise self._raise_all_failed(warnings, retry_afters)

    async def stream_text(
        self,
        prompt: list[LLMMessage] | PromptSections,
        *,
        mode: LLMMode = "research",
        temperature: float | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        """Stream text deltas with fallback strictly before the first yielded token."""
        entries, thinking_level = self.select_chain(mode)
        warnings: list[str] = []
        retry_afters: list[int] = []

        for entry in entries:
            adapter = self.providers.get(entry.provider)
            if adapter is None or not adapter.is_configured(self.settings):
                warnings.append(f"{entry.provider}:{entry.model} skipped (unconfigured)")
                continue

            budget = get_entry_context_budget(self.settings, entry, mode=mode)
            trimmed = trim_messages_to_budget(prompt, budget)
            est_tokens = estimate_messages_tokens(trimmed)

            ok, reason, wait_hint = await self.rate_limiter.acquire(entry, est_tokens)
            if not ok:
                warnings.append(f"{entry.provider}:{entry.model} skipped ({reason})")
                if wait_hint is not None:
                    retry_afters.append(wait_hint)
                continue

            active_thinking = thinking_level if entry.provider == "gemini" else None
            emitted_first_token = False
            try:
                async for delta in adapter.stream_text(
                    settings=self.settings,
                    model=entry.model,
                    messages=trimmed,
                    thinking_level=active_thinking,
                    temperature=temperature,
                ):
                    if not delta:
                        continue
                    if not emitted_first_token:
                        emitted_first_token = True
                        yield LLMStreamEvent(
                            type="selected",
                            provider=entry.provider,
                            model=entry.model,
                            warnings=list(warnings),
                        )
                    yield LLMStreamEvent(
                        type="token",
                        text=delta,
                        provider=entry.provider,
                        model=entry.model,
                    )

                if not emitted_first_token:
                    yield LLMStreamEvent(
                        type="selected",
                        provider=entry.provider,
                        model=entry.model,
                        warnings=list(warnings),
                    )
                yield LLMStreamEvent(
                    type="done",
                    provider=entry.provider,
                    model=entry.model,
                    warnings=list(warnings),
                )
                return
            except ProviderCallError as err:
                if emitted_first_token:
                    # Never fall back mid-stream after emitting tokens
                    raise
                cooldown_used = self.rate_limiter.mark_failure(entry, err.retry_after)
                retry_afters.append(err.retry_after or cooldown_used)
                warnings.append(
                    f"{entry.provider}:{entry.model} failed ({err.status_code}): {err.message[:160]}"
                )
                if not err.retryable:
                    raise
                if self.backoff_sec > 0:
                    await self.rate_limiter.sleep_fn(self.backoff_sec)

        raise self._raise_all_failed(warnings, retry_afters)
