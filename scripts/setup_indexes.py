#!/usr/bin/env python3
"""Bootstrap standard, TTL, unique, and Atlas Search/Vector indexes."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys

from pymongo import AsyncMongoClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.db import (  # noqa: E402
    atlas_search_index_models,
    ensure_atlas_search_indexes,
    ensure_standard_indexes,
)


async def run_bootstrap() -> int:
    settings = get_settings()
    try:
        uri, db_name = settings.require_mongo()
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    client: AsyncMongoClient = AsyncMongoClient(uri)
    try:
        await client.admin.command("ping")
        db = client[db_name]
        await ensure_standard_indexes(db)
        print("Standard, unique, and TTL indexes verified.")
        statuses = await ensure_atlas_search_indexes(db)
        for name, status in statuses.items():
            print(f"  - Search index '{name}': {status}")
        return 0
    finally:
        await client.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create MongoDB Atlas standard, TTL, unique, and Search indexes.",
    )
    parser.add_argument(
        "--print-json",
        action="store_true",
        help="Print Atlas Search & Vector Search index JSON definitions and exit.",
    )
    args = parser.parse_args()

    if args.print_json:
        models = [
            {
                "name": m.document["name"],
                "type": m.document["type"],
                "definition": m.document["definition"],
            }
            for m in atlas_search_index_models()
        ]
        print(json.dumps(models, indent=2))
        return 0

    return asyncio.run(run_bootstrap())


if __name__ == "__main__":
    raise SystemExit(main())
