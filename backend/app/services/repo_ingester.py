"""Hardened repository ingester (uploaded repo zip and shallow public git URL)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import posixpath
import subprocess
import tempfile
from typing import Any
from urllib.parse import urlparse
import zipfile

from app.config import Settings
from app.schemas import WorkspaceError
from app.services.parsers import _read_zip_member_bounded, validate_and_inspect_zip
from app.services.url_fetcher import DnsResolver, default_dns_resolver, validate_public_http_url

logger = logging.getLogger("workspace.repo")

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        "vendor",
        "venv",
        ".venv",
        "__pycache__",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        ".cache",
        "coverage",
        ".pytest_cache",
        ".mypy_cache",
        "pods",
    }
)

EXCLUDED_LOCKFILES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "pipfile.lock",
        "uv.lock",
        "composer.lock",
        "gemfile.lock",
        "go.sum",
        "flake.lock",
    }
)

EXCLUDED_SECRET_FILES: frozenset[str] = frozenset(
    {
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".npmrc",
        ".netrc",
        ".pypirc",
        "credentials.json",
        "service-account.json",
        "secrets.yaml",
        "secrets.yml",
    }
)

EXCLUDED_SECRET_EXTS: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".der"}
)

EXCLUDED_BINARY_EXTS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".svgz",
        ".mp3",
        ".wav",
        ".m4a",
        ".ogg",
        ".flac",
        ".mp4",
        ".mov",
        ".webm",
        ".avi",
        ".pdf",
        ".docx",
        ".pptx",
        ".xlsx",
        ".epub",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".pyc",
        ".pyo",
        ".so",
        ".dll",
        ".dylib",
        ".exe",
        ".bin",
        ".o",
        ".a",
        ".lib",
        ".wasm",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".eot",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".parquet",
        ".pkl",
        ".pt",
        ".onnx",
        ".safetensors",
    }
)


def is_excluded_repo_path(raw_rel_path: str) -> bool:
    """Return True if path points to vendor dirs, lockfiles, .env, keys, or binaries."""
    normalized = raw_rel_path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    if not normalized or normalized.endswith("/"):
        return True
    parts = [p for p in normalized.split("/") if p]
    if not parts:
        return True
    if any(part.lower() in EXCLUDED_DIRS for part in parts[:-1]):
        return True

    filename = parts[-1]
    lower_name = filename.lower()
    if lower_name in EXCLUDED_DIRS:
        return True
    if lower_name in EXCLUDED_LOCKFILES:
        return True
    if lower_name == ".env" or lower_name.startswith(".env.") or lower_name.endswith(".env"):
        return True
    if lower_name in EXCLUDED_SECRET_FILES:
        return True

    ext = posixpath.splitext(lower_name)[1]
    if ext in EXCLUDED_SECRET_EXTS or ext in EXCLUDED_BINARY_EXTS:
        return True
    return False


def chunk_code_file(
    rel_path: str,
    raw_bytes: bytes,
    *,
    chunk_tokens: int,
    overlap_lines: int = 8,
) -> list[tuple[dict[str, str], str]]:
    """Decode text file cleanly (skipping NUL-byte binaries) and split with path+lines locators."""
    if not raw_bytes or b"\x00" in raw_bytes[:8192]:
        return []

    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if not any(line.strip() for line in lines):
        return []

    max_chars = max(200, chunk_tokens * 4 - 80)
    units: list[tuple[dict[str, str], str]] = []
    start_idx = 0
    n_lines = len(lines)

    while start_idx < n_lines:
        cur_chars = 0
        end_idx = start_idx
        while end_idx < n_lines:
            line_cost = len(lines[end_idx]) + 1
            if end_idx > start_idx and cur_chars + line_cost > max_chars:
                break
            cur_chars += line_cost
            end_idx += 1

        slice_text = "\n".join(lines[start_idx:end_idx]).strip()
        if slice_text:
            start_num = start_idx + 1
            end_num = end_idx
            loc = {"path": rel_path, "lines": f"{start_num}-{end_num}"}
            formatted = f"// {rel_path}:{start_num}-{end_num}\n{slice_text}"
            units.append((loc, formatted))

        if end_idx >= n_lines:
            break
        next_start = max(start_idx + 1, end_idx - overlap_lines)
        start_idx = next_start

    return units


def parse_repo_zip(
    file_path: str,
    max_unzipped_bytes: int,
    *,
    chunk_tokens: int = 450,
) -> list[tuple[dict[str, Any], str]]:
    """Validate and extract code units from an uploaded repository .zip safely."""
    safe_names = validate_and_inspect_zip(file_path, max_unzipped_bytes)
    units: list[tuple[dict[str, Any], str]] = []
    budget = [max_unzipped_bytes]

    # Strip single shared top-level archive folder (e.g. repo-main/src/... -> src/...)
    clean_entries = sorted(n.replace("\\", "/") for n in safe_names)
    top_dirs = {p.split("/", 1)[0] for p in clean_entries if "/" in p}
    strip_prefix = f"{next(iter(top_dirs))}/" if len(top_dirs) == 1 else ""

    with zipfile.ZipFile(file_path, "r") as zf:
        for orig_name in sorted(safe_names):
            norm = orig_name.replace("\\", "/")
            rel = norm[len(strip_prefix) :] if (strip_prefix and norm.startswith(strip_prefix)) else norm
            if is_excluded_repo_path(rel):
                continue
            raw_bytes = _read_zip_member_bounded(zf, orig_name, budget, max_unzipped_bytes)
            units.extend(chunk_code_file(rel, raw_bytes, chunk_tokens=chunk_tokens))

    return units


def _walk_and_extract_repo_dir(
    root_dir: Path,
    *,
    max_unzipped_bytes: int,
    chunk_tokens: int,
) -> tuple[list[tuple[dict[str, Any], str]], str]:
    """Walk a cloned repo directory without following symlinks and build code units + hash."""
    units: list[tuple[dict[str, Any], str]] = []
    digest = hashlib.sha256()
    remaining = max_unzipped_bytes

    file_paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_dir, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in EXCLUDED_DIRS)
        for fname in sorted(filenames):
            full_path = Path(dirpath) / fname
            if full_path.is_symlink():
                continue
            file_paths.append(full_path)

    for full_path in file_paths:
        rel_path = full_path.relative_to(root_dir).as_posix()
        if is_excluded_repo_path(rel_path):
            continue
        size = full_path.stat().st_size
        remaining -= size
        if remaining < 0:
            raise WorkspaceError(
                413,
                "too_large",
                f"Cloned repository exceeds MAX_UNZIPPED_BYTES ({max_unzipped_bytes} bytes).",
            )
        raw_bytes = full_path.read_bytes()
        digest.update(rel_path.encode("utf-8"))
        digest.update(raw_bytes)
        units.extend(chunk_code_file(rel_path, raw_bytes, chunk_tokens=chunk_tokens))

    return units, digest.hexdigest()


async def clone_and_parse_git_repo(
    repo_url: str,
    *,
    settings: Settings,
    resolver: DnsResolver = default_dns_resolver,
    clone_runner: Any | None = None,
) -> tuple[str, list[tuple[dict[str, Any], str]], str]:
    """SSRF-check repo URL, shallow-clone with hooks/submodules disabled, and extract units."""
    safe_url = await validate_public_http_url(repo_url, resolver=resolver)
    parsed = urlparse(safe_url)
    slug = parsed.path.strip("/").removesuffix(".git")
    title = slug.split("/")[-2] + "/" + slug.split("/")[-1] if "/" in slug else (slug or parsed.netloc)

    def _default_clone(url: str, dest: str) -> None:
        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        cmd = [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "submodule.recurse=false",
            "-c",
            "protocol.file.allow=never",
            "clone",
            "--depth",
            "1",
            "--no-tags",
            "--",
            url,
            dest,
        ]
        try:
            subprocess.run(
                cmd,
                env=env,
                timeout=60,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError(400, "bad_input", "Git clone timed out.") from exc
        except subprocess.CalledProcessError as exc:
            err_msg = (exc.stderr or exc.stdout or str(exc)).strip()[:240]
            raise WorkspaceError(400, "bad_input", f"Could not clone repository: {err_msg}") from exc

    runner = clone_runner or _default_clone

    def _run_sync() -> tuple[list[tuple[dict[str, Any], str]], str]:
        with tempfile.TemporaryDirectory(prefix="repo_clone_") as tmp_dir:
            repo_dir = Path(tmp_dir) / "repo"
            runner(safe_url, str(repo_dir))
            return _walk_and_extract_repo_dir(
                repo_dir,
                max_unzipped_bytes=settings.max_unzipped_bytes,
                chunk_tokens=settings.chunk_tokens,
            )

    units, content_hash = await asyncio.to_thread(_run_sync)
    if not units:
        raise WorkspaceError(
            400,
            "bad_input",
            "Repository contained no indexable source files after exclusions.",
        )
    return title[:255], units, content_hash
