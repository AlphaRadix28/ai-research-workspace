"""Parallel async live fetchers (web, reddit, hn, se, arxiv) with 24h url_cache."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta, timezone
import hashlib
import html
from html.parser import HTMLParser
import logging
import time
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import httpx
from pydantic import BaseModel, Field

from app.config import Settings
from app.schemas import TraceStep, utc_now

logger = logging.getLogger("workspace.fetchers")

_ARXIV_LOCK = asyncio.Lock()
_LAST_ARXIV_CALL_AT: float = 0.0
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


class LiveDocument(BaseModel):
    """Normalized item fetched from a live external source."""

    source_type: str
    title: str
    url: str | None = None
    text: str
    locator: dict[str, Any] = Field(default_factory=dict)


@dataclass
class FetcherRunResult:
    """Combined fetched live documents and per-source execution trace steps."""

    docs: list[LiveDocument] = field(default_factory=list)
    traces: list[TraceStep] = field(default_factory=list)


class _HTMLTextExtractor(HTMLParser):
    """Lightweight HTML-to-plain-text stripper using stdlib HTMLParser."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data:
            self._parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _ = attrs
        if tag in {"p", "br", "li", "pre", "code", "div"}:
            self._parts.append(" ")

    def text(self) -> str:
        raw = "".join(self._parts)
        return " ".join(html.unescape(raw).split())


def strip_html(raw_html: str) -> str:
    """Strip HTML markup and decode HTML entities cleanly."""
    if not raw_html:
        return ""
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.text()


def _fetcher_cache_key(source_type: str, query: str) -> str:
    normalized = f"fetcher:{source_type}:{query.strip().lower()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


async def _read_cached_payload(db: Any, cache_hash: str) -> list[LiveDocument] | None:
    if db is None:
        return None
    now = utc_now()
    cached = await db["url_cache"].find_one({"url_hash": cache_hash})
    if not cached or not isinstance(cached.get("payload"), list):
        return None
    exp = cached.get("expires_at")
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp is not None and exp <= now:
        return None
    return [LiveDocument(**item) for item in cached["payload"]]


async def _write_cached_payload(
    db: Any, cache_hash: str, docs: list[LiveDocument], ttl_hours: int
) -> None:
    if db is None:
        return
    expires_at = utc_now() + timedelta(hours=ttl_hours)
    await db["url_cache"].update_one(
        {"url_hash": cache_hash},
        {
            "$set": {
                "_id": cache_hash,
                "url_hash": cache_hash,
                "payload": [d.model_dump() for d in docs],
                "expires_at": expires_at,
            }
        },
        upsert=True,
    )


async def _fetch_tavily(
    *,
    query: str,
    settings: Settings,
    reddit_only: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LiveDocument]:
    api_key = settings.require_tavily()
    payload: dict[str, Any] = {
        "api_key": api_key,
        "query": query,
        "search_depth": "basic",
        "max_results": 5,
        "include_raw_content": not reddit_only,
    }
    if reddit_only:
        payload["include_domains"] = ["reddit.com"]

    async with httpx.AsyncClient(
        timeout=float(settings.fetch_timeout_sec),
        transport=transport,
    ) as client:
        resp = await client.post("https://api.tavily.com/search", json=payload)
        resp.raise_for_status()
        data = resp.json()

    docs: list[LiveDocument] = []
    source_type = "reddit" if reddit_only else "web"
    for idx, item in enumerate(data.get("results", []), start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("url") or source_type).strip()[:200]
        url = str(item.get("url") or "").strip() or None
        raw = "" if reddit_only else str(item.get("raw_content") or "")
        snippet = str(item.get("content") or "")
        body = (raw or snippet).strip()[: settings.max_page_chars]
        if not body:
            continue
        docs.append(
            LiveDocument(
                source_type=source_type,
                title=title,
                url=url,
                text=body,
                locator={"section": idx},
            )
        )
    return docs


async def _fetch_hn(
    *,
    query: str,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LiveDocument]:
    base = settings.hn_base_url.rstrip("/")
    async with httpx.AsyncClient(
        timeout=float(settings.fetch_timeout_sec),
        transport=transport,
    ) as client:
        resp = await client.get(
            f"{base}/search",
            params={"query": query, "hitsPerPage": 8},
        )
        resp.raise_for_status()
        data = resp.json()

    docs: list[LiveDocument] = []
    for idx, hit in enumerate(data.get("hits", []), start=1):
        if not isinstance(hit, dict):
            continue
        oid = str(hit.get("objectID") or "").strip()
        title = str(hit.get("title") or hit.get("story_title") or "Hacker News").strip()[:200]
        url = str(hit.get("url") or hit.get("story_url") or "").strip()
        if not url and oid:
            url = f"https://news.ycombinator.com/item?id={oid}"
        text_raw = str(hit.get("story_text") or hit.get("comment_text") or "").strip()
        body = strip_html(text_raw) or title
        body = body[: settings.max_page_chars]
        if not body:
            continue
        docs.append(
            LiveDocument(
                source_type="hn",
                title=title,
                url=url or None,
                text=f"{title}\n{body}" if title not in body else body,
                locator={"section": idx},
            )
        )
    return docs


async def _fetch_stackexchange(
    *,
    query: str,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LiveDocument]:
    base = settings.stackexchange_base_url.rstrip("/")
    params: dict[str, Any] = {
        "order": "desc",
        "sort": "relevance",
        "q": query,
        "site": "stackoverflow",
        "filter": "withbody",
        "pagesize": 8,
    }
    if settings.stackexchange_key:
        params["key"] = settings.stackexchange_key

    async with httpx.AsyncClient(
        timeout=float(settings.fetch_timeout_sec),
        transport=transport,
    ) as client:
        resp = await client.get(f"{base}/search/advanced", params=params)
        resp.raise_for_status()
        data = resp.json()

    docs: list[LiveDocument] = []
    for idx, item in enumerate(data.get("items", []), start=1):
        if not isinstance(item, dict):
            continue
        title = html.unescape(str(item.get("title") or "Stack Overflow")).strip()[:200]
        url = str(item.get("link") or "").strip() or None
        body = strip_html(str(item.get("body") or ""))[: settings.max_page_chars]
        if not body:
            body = title
        docs.append(
            LiveDocument(
                source_type="se",
                title=title,
                url=url,
                text=f"{title}\n{body}",
                locator={"section": idx},
            )
        )
    return docs


async def _fetch_arxiv(
    *,
    query: str,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    now_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> list[LiveDocument]:
    """Fetch arXiv Atom entries strictly honoring ARXIV_MIN_INTERVAL_SEC before timeout."""
    global _LAST_ARXIV_CALL_AT

    base = settings.arxiv_base_url.rstrip("/")
    url = f"{base}?search_query=all:{quote_plus(query)}&start=0&max_results=6"

    async with _ARXIV_LOCK:
        now = now_fn()
        wait_needed = (_LAST_ARXIV_CALL_AT + float(settings.arxiv_min_interval_sec)) - now
        if _LAST_ARXIV_CALL_AT > 0.0 and wait_needed > 0:
            await sleep_fn(wait_needed)
        # Mark dispatch time after wait; HTTP timeout starts strictly after wait.
        _LAST_ARXIV_CALL_AT = now_fn()

        async def _http_call() -> str:
            async with httpx.AsyncClient(
                timeout=float(settings.fetch_timeout_sec),
                transport=transport,
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.text

        xml_text = await asyncio.wait_for(_http_call(), timeout=float(settings.fetch_timeout_sec))

    root = ET.fromstring(xml_text)
    docs: list[LiveDocument] = []
    for idx, entry in enumerate(root.findall("atom:entry", _ATOM_NS), start=1):
        title_el = entry.find("atom:title", _ATOM_NS)
        summary_el = entry.find("atom:summary", _ATOM_NS)
        id_el = entry.find("atom:id", _ATOM_NS)
        title = " ".join((title_el.text or "").split())[:200] if title_el is not None else "arXiv Paper"
        summary = " ".join((summary_el.text or "").split())[: settings.max_page_chars] if summary_el is not None else ""
        abs_url = (id_el.text or "").strip() if id_el is not None else ""
        if not summary and not title:
            continue
        docs.append(
            LiveDocument(
                source_type="arxiv",
                title=title or "arXiv Paper",
                url=abs_url or None,
                text=f"{title}\n{summary}".strip(),
                locator={"section": idx},
            )
        )
    return docs


def _allocate_fetcher_pairs(
    sources: list[str],
    queries: list[str],
    tavily_max_searches: int,
) -> list[tuple[str, str]]:
    """Expand (source_type, query) jobs while capping total Tavily calls to TAVILY_MAX_SEARCHES."""
    pairs: list[tuple[str, str]] = []
    non_tavily = [s for s in sources if s not in {"web", "reddit"}]
    for q in queries:
        for src in non_tavily:
            pairs.append((src, q))

    # Interleave web/reddit across queries so both get a fair share within tavily_max_searches
    tavily_sources = [s for s in sources if s in {"web", "reddit"}]
    tavily_used = 0
    for q in queries:
        for src in tavily_sources:
            if tavily_used >= max(0, tavily_max_searches):
                break
            pairs.append((src, q))
            tavily_used += 1
    return pairs


async def run_parallel_fetchers(
    *,
    queries: list[str],
    sources: list[str],
    db: Any,
    settings: Settings,
    transports: dict[str, httpx.AsyncBaseTransport] | None = None,
    arxiv_now_fn: Callable[[], float] = time.monotonic,
    arxiv_sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> FetcherRunResult:
    """Run selected live fetchers in parallel using url_cache and return_exceptions=True."""
    clean_queries = [q.strip() for q in queries if q and q.strip()][:3]
    clean_sources = [s.strip().lower() for s in sources if s and s.strip()]
    if not clean_queries or not clean_sources:
        return FetcherRunResult()

    jobs = _allocate_fetcher_pairs(
        clean_sources, clean_queries, settings.tavily_max_searches
    )
    if not jobs:
        return FetcherRunResult()

    transports_map = transports or {}

    async def _run_one(src: str, query: str) -> tuple[str, list[LiveDocument], TraceStep]:
        t0 = time.monotonic()
        cache_hash = _fetcher_cache_key(src, query)
        cached = await _read_cached_payload(db, cache_hash)
        if cached is not None:
            ms = int((time.monotonic() - t0) * 1000)
            return (
                src,
                cached,
                TraceStep(
                    step=f"fetch:{src}",
                    status="ok",
                    ms=ms,
                    detail=f"{len(cached)} docs (cached)",
                ),
            )

        transport = transports_map.get(src)
        try:
            if src == "web":
                docs = await asyncio.wait_for(
                    _fetch_tavily(
                        query=query,
                        settings=settings,
                        reddit_only=False,
                        transport=transport,
                    ),
                    timeout=float(settings.fetch_timeout_sec),
                )
            elif src == "reddit":
                docs = await asyncio.wait_for(
                    _fetch_tavily(
                        query=query,
                        settings=settings,
                        reddit_only=True,
                        transport=transport,
                    ),
                    timeout=float(settings.fetch_timeout_sec),
                )
            elif src == "hn":
                docs = await asyncio.wait_for(
                    _fetch_hn(query=query, settings=settings, transport=transport),
                    timeout=float(settings.fetch_timeout_sec),
                )
            elif src == "se":
                docs = await asyncio.wait_for(
                    _fetch_stackexchange(query=query, settings=settings, transport=transport),
                    timeout=float(settings.fetch_timeout_sec),
                )
            elif src == "arxiv":
                # arXiv timeout applies inside _fetch_arxiv after ARXIV_MIN_INTERVAL_SEC wait
                docs = await _fetch_arxiv(
                    query=query,
                    settings=settings,
                    transport=transport,
                    now_fn=arxiv_now_fn,
                    sleep_fn=arxiv_sleep_fn,
                )
            else:
                return (
                    src,
                    [],
                    TraceStep(step=f"fetch:{src}", status="warn", detail="unsupported source"),
                )

            await _write_cached_payload(db, cache_hash, docs, settings.url_cache_ttl_hours)
            ms = int((time.monotonic() - t0) * 1000)
            return (
                src,
                docs,
                TraceStep(
                    step=f"fetch:{src}",
                    status="ok",
                    ms=ms,
                    detail=f"{len(docs)} docs",
                ),
            )
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            logger.warning("Live fetcher %s failed for query %r: %s", src, query, exc)
            return (
                src,
                [],
                TraceStep(
                    step=f"fetch:{src}",
                    status="warn",
                    ms=ms,
                    detail=str(exc)[:140] or "fetch failed",
                ),
            )

    raw_results = await asyncio.gather(
        *(_run_one(src, q) for src, q in jobs),
        return_exceptions=True,
    )

    all_docs: list[LiveDocument] = []
    traces: list[TraceStep] = []
    seen_url_texts: set[tuple[str | None, str]] = set()
    for item in raw_results:
        if isinstance(item, Exception):
            traces.append(
                TraceStep(step="fetch", status="warn", detail=str(item)[:140])
            )
            continue
        _src, docs, trace_step = item
        traces.append(trace_step)
        for doc in docs:
            dedupe_key = (doc.url, doc.text[:200])
            if dedupe_key not in seen_url_texts:
                seen_url_texts.add(dedupe_key)
                all_docs.append(doc)

    return FetcherRunResult(docs=all_docs, traces=traces)
