"""Phase 12 tests: Production Compose, Caddy HTTPS config, R2 CORS helper, backups & Demo Mode."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from configure_r2_cors import build_cors_rules  # noqa: E402


def test_production_compose_and_caddy_hardening() -> None:
    caddy = (REPO_ROOT / "Caddyfile").read_text(encoding="utf-8")
    assert "Strict-Transport-Security" in caddy
    assert "handle_path /api/*" in caddy
    assert "reverse_proxy api:8000" in caddy
    assert "flush_interval -1" in caddy
    assert "try_files {path} /index.html" in caddy

    compose = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "ENV: production" in compose
    assert "VITE_API_BASE_URL: /api" in compose
    assert "restart: unless-stopped" in compose
    assert 'command: ["python", "-m", "app.worker"]' in compose

    backend_df = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "ffmpeg" in backend_df
    assert "tesseract-ocr" in backend_df
    assert "COPY scripts /app/scripts" in backend_df

    frontend_df = (REPO_ROOT / "frontend" / "Dockerfile.prod").read_text(encoding="utf-8")
    assert "npm run build" in frontend_df
    assert "caddy:2-alpine" in frontend_df


def test_backup_script_and_r2_cors_rules() -> None:
    backup_script = REPO_ROOT / "scripts" / "backup.sh"
    assert backup_script.exists()
    syntax = subprocess.run(
        ["bash", "-n", str(backup_script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr

    rules = build_cors_rules(
        ["https://research.example.com/", "http://localhost:5173", "https://research.example.com"]
    )
    assert len(rules) == 1
    assert rules[0]["AllowedOrigins"] == [
        "https://research.example.com",
        "http://localhost:5173",
    ]
    assert rules[0]["ExposeHeaders"] == ["ETag"]
    assert "PUT" in rules[0]["AllowedMethods"]


def test_offline_demo_bundle_structure() -> None:
    demo_ts = (REPO_ROOT / "frontend" / "src" / "lib" / "demoData.ts").read_text(encoding="utf-8")
    api_ts = (REPO_ROOT / "frontend" / "src" / "lib" / "api.ts").read_text(encoding="utf-8")
    assert 'export function isDemoMode' in api_ts
    assert 'if (isDemoMode())' in api_ts
    for symbol in (
        "DEMO_NOTEBOOK",
        "DEMO_SOURCES",
        "DEMO_MESSAGES",
        "DEMO_ARTIFACTS",
        "DEMO_CITATIONS",
    ):
        assert symbol in demo_ts

    # Verify CLI script prints valid JSON CORS output without external credentials
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "configure_r2_cors.py"), "--print-only"],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(res.stdout)
    assert parsed["CORSRules"][0]["ExposeHeaders"] == ["ETag"]
