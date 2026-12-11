#!/usr/bin/env python3
"""Configure Cloudflare R2 bucket CORS for browser multipart uploads (ExposeHeaders: ['ETag'])."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import boto3

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import get_settings  # noqa: E402


def build_cors_rules(origins: list[str]) -> list[dict[str, object]]:
    cleaned = list(dict.fromkeys(o.strip().rstrip("/") for o in origins if o.strip()))
    return [
        {
            "AllowedOrigins": cleaned,
            "AllowedMethods": ["PUT", "GET", "HEAD"],
            "AllowedHeaders": ["*"],
            "ExposeHeaders": ["ETag"],
            "MaxAgeSeconds": 3600,
        }
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply R2 CORS policy allowing presigned PUT + exposing ETag."
    )
    parser.add_argument(
        "--origin",
        action="append",
        default=[],
        help="Extra HTTPS/HTTP origin to include alongside FRONTEND_URL.",
    )
    parser.add_argument(
        "--print-only",
        action="store_true",
        help="Print computed CORS JSON without calling Cloudflare R2.",
    )
    args = parser.parse_args()

    settings = get_settings()
    origins = [settings.frontend_url, *args.origin]
    rules = build_cors_rules(origins)

    if args.print_only:
        print(json.dumps({"CORSRules": rules}, indent=2))
        return 0

    endpoint, bucket, key_id, secret = settings.require_r2()
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
    )
    client.put_bucket_cors(Bucket=bucket, CORSConfiguration={"CORSRules": rules})
    print(f"Updated CORS on bucket '{bucket}' for origins: {rules[0]['AllowedOrigins']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
