"""SSRF-safe URL validation, Jina Reader fetching, and 24h Mongo url_cache."""

from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
import hashlib
import ipaddress
import socket
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.schemas import WorkspaceError, utc_now

DnsResolver = Callable[[str, int], Awaitable[list[str]]]


async def default_dns_resolver(hostname: str, port: int) -> list[str]:
    """Resolve hostname via asyncio.to_thread to avoid blocking the event loop."""

    def _resolve() -> list[str]:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        return [str(info[4][0]) for info in infos if info[4]]

    return await asyncio.to_thread(_resolve)


def _is_disallowed_ip(ip_text: str) -> bool:
    """Reject private, loopback, link-local, reserved, multicast, and unspecified IPs."""
    raw = ip_text.split("%", 1)[0]  # strip IPv6 zone index if present
    ip = ipaddress.ip_address(raw)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or not ip.is_global
    )


async def validate_public_http_url(
    url: str,
    resolver: DnsResolver = default_dns_resolver,
) -> str:
    """Ensure URL is http(s) and does not resolve to internal/non-global IPs."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise WorkspaceError(400, "bad_input", "Only http and https URLs are allowed.")
    if not parsed.hostname:
        raise WorkspaceError(400, "bad_input", "URL must contain a valid hostname.")
    if parsed.username or parsed.password:
        raise WorkspaceError(400, "bad_input", "URL credentials are not allowed.")

    hostname = parsed.hostname.strip().lower()
    if hostname in {"localhost", "localhost.localdomain"}:
        raise WorkspaceError(400, "bad_input", "Localhost URLs are not allowed.")

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    # Check literal IP directly first
    try:
        if _is_disallowed_ip(hostname):
            raise WorkspaceError(
                400, "bad_input", f"Disallowed private/internal IP: {hostname}"
            )
        return parsed.geturl()
    except ValueError:
        pass

    # Resolve DNS and verify every returned address is global/public
    try:
        ips = await resolver(hostname, port)
    except OSError as exc:
        raise WorkspaceError(
            400, "bad_input", f"Could not resolve host '{hostname}': {exc}"
        ) from exc

    if not ips:
        raise WorkspaceError(400, "bad_input", f"Host '{hostname}' returned no IPs.")

    for ip_str in ips:
        if _is_disallowed_ip(ip_str):
            raise WorkspaceError(
                400,
                "bad_input",
                f"URL host '{hostname}' resolves to a restricted IP address.",
            )

    return parsed.geturl()


def _extract_title(markdown: str, fallback_url: str) -> str:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            if title:
                return title[:200]
        if stripped.lower().startswith("title:"):
            title = stripped.split(":", 1)[1].strip()
            if title:
                return title[:200]
    parsed = urlparse(fallback_url)
    return (parsed.netloc + parsed.path).strip("/")[:200] or fallback_url[:200]


async def fetch_url_via_jina(
    url: str,
    db: Any,
    settings: Settings,
    resolver: DnsResolver = default_dns_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, str]:
    """Validate URL, check 24h url_cache, or fetch clean Markdown via Jina Reader."""
    safe_url = await validate_public_http_url(url, resolver=resolver)
    url_hash = hashlib.sha256(safe_url.encode("utf-8")).hexdigest()
    now = utc_now()

    cached = await db["url_cache"].find_one({"url_hash": url_hash})
    if cached and cached.get("markdown"):
        exp = cached.get("expires_at")
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp is None or exp > now:
            return str(cached.get("title") or safe_url), str(cached["markdown"])

    jina_base = settings.jina_base_url.rstrip("/")
    target = f"{jina_base}/{safe_url}"
    headers = {"Accept": "text/markdown"}
    if settings.jina_api_key:
        headers["Authorization"] = f"Bearer {settings.jina_api_key}"

    async with httpx.AsyncClient(
        timeout=float(settings.fetch_timeout_sec),
        transport=transport,
        follow_redirects=False,
    ) as client:
        try:
            resp = await client.get(target, headers=headers)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise WorkspaceError(
                400,
                "bad_input",
                f"URL fetch failed with HTTP {exc.response.status_code}.",
            ) from exc
        except httpx.RequestError as exc:
            raise WorkspaceError(
                400,
                "bad_input",
                f"URL fetch error: {exc}",
            ) from exc

    markdown = resp.text.strip()
    if not markdown:
        raise WorkspaceError(400, "bad_input", "Fetched URL returned empty content.")

    title = _extract_title(markdown, safe_url)
    expires_at = now + timedelta(hours=settings.url_cache_ttl_hours)

    await db["url_cache"].update_one(
        {"url_hash": url_hash},
        {
            "$set": {
                "_id": url_hash,
                "url_hash": url_hash,
                "title": title,
                "markdown": markdown,
                "expires_at": expires_at,
            }
        },
        upsert=True,
    )
    return title, markdown
