#!/usr/bin/env python3
"""Production deployment preflight validator for AI Research Workspace."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]

REQUIRED_DEPLOY_FILES = (
    "Caddyfile",
    "docker-compose.prod.yml",
    "frontend/Dockerfile.prod",
    "backend/Dockerfile",
    "scripts/backup.sh",
    "scripts/configure_r2_cors.py",
    ".github/workflows/ci.yml",
    ".github/workflows/deploy.yml",
    ".dockerignore",
)

REQUIRED_ENV_KEYS = (
    "DOMAIN",
    "FRONTEND_URL",
    "APP_TOKEN",
    "MONGODB_URI",
    "R2_ENDPOINT",
    "R2_BUCKET",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
)

LLM_KEY_NAMES = ("GEMINI_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY")


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse key=value pairs from a dotenv file using stdlib only."""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def check_files() -> list[str]:
    """Verify all required deployment artifacts are present."""
    errors: list[str] = []
    for rel in REQUIRED_DEPLOY_FILES:
        if not (REPO_ROOT / rel).is_file():
            errors.append(f"Missing required deployment file: {rel}")
    return errors


def check_env(env_path: Path) -> tuple[list[str], list[str]]:
    """Validate production .env settings; return (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    if not env_path.is_file():
        return [f"Missing environment file: {env_path}"], warnings

    env = parse_env_file(env_path)

    for key in REQUIRED_ENV_KEYS:
        if not env.get(key):
            errors.append(f"Missing or empty required env var: {key}")

    if not any(env.get(k) for k in LLM_KEY_NAMES):
        errors.append(
            f"Configure at least one LLM key ({', '.join(LLM_KEY_NAMES)})."
        )

    domain = env.get("DOMAIN", "").strip()
    frontend_url = env.get("FRONTEND_URL", "").strip().rstrip("/")
    if domain:
        if "://" in domain or "/" in domain:
            errors.append(
                f"DOMAIN should be a bare hostname (e.g. research.example.com), got '{domain}'."
            )
        elif domain == "localhost":
            warnings.append("DOMAIN is set to 'localhost'; TLS certificates will not be issued.")
        elif frontend_url and frontend_url != f"https://{domain}":
            warnings.append(
                f"FRONTEND_URL ('{frontend_url}') does not match 'https://{domain}'."
            )

    if frontend_url and not frontend_url.startswith("https://") and "localhost" not in frontend_url:
        warnings.append(f"FRONTEND_URL ('{frontend_url}') should use https:// in production.")

    app_token = env.get("APP_TOKEN", "")
    if app_token and (len(app_token) < 24 or "replace-with" in app_token):
        warnings.append("APP_TOKEN looks short or placeholder-like; use a 32+ char random secret.")

    vite_api = env.get("VITE_API_BASE_URL", "")
    if vite_api and vite_api != "/api":
        warnings.append(
            f"VITE_API_BASE_URL is '{vite_api}'; docker-compose.prod.yml builds Caddy with '/api'."
        )

    if not env.get("TAVILY_API_KEY"):
        warnings.append("TAVILY_API_KEY is empty; live Tavily web discovery will be disabled.")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify deployment files and production .env readiness."
    )
    parser.add_argument(
        "--files-only",
        action="store_true",
        help="Only check repository deployment files (skip .env validation).",
    )
    parser.add_argument(
        "--env-file",
        default=str(REPO_ROOT / ".env"),
        help="Path to the production .env file (default: .env).",
    )
    args = parser.parse_args()

    errors = check_files()
    warnings: list[str] = []

    if not args.files_only:
        env_errors, env_warnings = check_env(Path(args.env_file))
        errors.extend(env_errors)
        warnings.extend(env_warnings)

    for warn in warnings:
        print(f"WARN: {warn}", file=sys.stderr)
    for err in errors:
        print(f"ERROR: {err}", file=sys.stderr)

    if errors:
        return 1

    scope = "deployment files" if args.files_only else "deployment files + production .env"
    print(f"Preflight OK ({scope}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
