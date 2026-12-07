#!/usr/bin/env python3
"""List available NVIDIA NIM model IDs via NVIDIA_BASE_URL/models (runs without Mongo/R2)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import Settings, get_settings  # noqa: E402


def fetch_nvidia_models(
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
) -> list[str]:
    """Fetch and sort model IDs from NVIDIA NIM /v1/models."""
    api_key, base_url = settings.require_nvidia()
    url = f"{base_url}/models"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    with httpx.Client(timeout=30.0, transport=transport) as client:
        response = client.get(url, headers=headers)
        response.raise_for_status()
        payload = response.json()

    items = payload.get("data", [])
    model_ids = [
        str(item["id"]).strip()
        for item in items
        if isinstance(item, dict) and item.get("id")
    ]
    return sorted(set(model_ids))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="List NVIDIA NIM model IDs for NVIDIA_SMART / NVIDIA_FAST.",
    )
    parser.add_argument(
        "--filter",
        default="",
        help="Optional case-insensitive substring filter for model IDs.",
    )
    args = parser.parse_args()

    settings = get_settings()
    try:
        model_ids = fetch_nvidia_models(settings)
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPStatusError as exc:
        print(
            f"NVIDIA API returned HTTP {exc.response.status_code}: {exc.response.text}",
            file=sys.stderr,
        )
        return 1
    except httpx.RequestError as exc:
        print(f"Network error contacting NVIDIA API: {exc}", file=sys.stderr)
        return 1

    needle = args.filter.strip().lower()
    if needle:
        model_ids = [m for m in model_ids if needle in m.lower()]

    if not model_ids:
        print("No matching models returned.")
        return 0

    print(f"Found {len(model_ids)} NVIDIA model(s):")
    for model_id in model_ids:
        print(f"  - {model_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
