"""Cloudflare R2 (S3-compatible) multipart upload and object management service."""

from __future__ import annotations

import asyncio
from functools import lru_cache
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import Settings, get_settings
from app.schemas import WorkspaceError


class R2ServiceProtocol(Protocol):
    """Protocol for R2 operations (enables clean test doubles)."""

    async def create_multipart_upload(self, key: str) -> str: ...

    async def presign_upload_part(
        self, key: str, upload_id: str, part_number: int, expires_in: int = 3600
    ) -> str: ...

    async def complete_multipart_upload(
        self, key: str, upload_id: str, parts: list[dict[str, object]]
    ) -> None: ...

    async def abort_multipart_upload(self, key: str, upload_id: str) -> None: ...

    async def head_object_size(self, key: str) -> int: ...

    async def download_to_file(self, key: str, dest_path: str) -> None: ...

    async def delete_objects(self, keys: list[str]) -> None: ...


class R2Client:
    """Async wrapper over boto3 S3 client configured for Cloudflare R2."""

    def __init__(
        self,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
    ) -> None:
        self.bucket = bucket
        self._client = boto3.client(
            service_name="s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )

    async def create_multipart_upload(self, key: str) -> str:
        resp = await asyncio.to_thread(
            self._client.create_multipart_upload,
            Bucket=self.bucket,
            Key=key,
        )
        return str(resp["UploadId"])

    async def presign_upload_part(
        self, key: str, upload_id: str, part_number: int, expires_in: int = 3600
    ) -> str:
        return str(
            await asyncio.to_thread(
                self._client.generate_presigned_url,
                "upload_part",
                Params={
                    "Bucket": self.bucket,
                    "Key": key,
                    "UploadId": upload_id,
                    "PartNumber": part_number,
                },
                ExpiresIn=expires_in,
            )
        )

    async def complete_multipart_upload(
        self, key: str, upload_id: str, parts: list[dict[str, object]]
    ) -> None:
        sorted_parts = sorted(
            [
                {"PartNumber": int(p["PartNumber"]), "ETag": str(p["ETag"])}
                for p in parts
            ],
            key=lambda item: item["PartNumber"],
        )
        await asyncio.to_thread(
            self._client.complete_multipart_upload,
            Bucket=self.bucket,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": sorted_parts},
        )

    async def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.abort_multipart_upload,
                Bucket=self.bucket,
                Key=key,
                UploadId=upload_id,
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchUpload", "404", "NoSuchKey"}:
                return
            raise

    async def head_object_size(self, key: str) -> int:
        resp = await asyncio.to_thread(
            self._client.head_object,
            Bucket=self.bucket,
            Key=key,
        )
        return int(resp["ContentLength"])

    async def download_to_file(self, key: str, dest_path: str) -> None:
        """Stream an R2 object directly to disk without buffering it in RAM."""

        def _stream_download() -> None:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            body = resp["Body"]
            try:
                with open(dest_path, "wb") as fh:
                    for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                        if chunk:
                            fh.write(chunk)
            finally:
                body.close()

        await asyncio.to_thread(_stream_download)

    async def delete_objects(self, keys: list[str]) -> None:
        cleaned = [k for k in keys if k]
        if not cleaned:
            return
        for idx in range(0, len(cleaned), 1000):
            batch = cleaned[idx : idx + 1000]
            await asyncio.to_thread(
                self._client.delete_objects,
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
            )


@lru_cache(maxsize=4)
def _cached_r2_client(
    endpoint: str, bucket: str, access_key: str, secret_key: str
) -> R2Client:
    return R2Client(endpoint, bucket, access_key, secret_key)


def get_r2_client(settings: Settings | None = None) -> R2Client:
    """FastAPI dependency returning lazy-validated R2Client."""
    cfg = settings or get_settings()
    try:
        endpoint, bucket, access_key, secret_key = cfg.require_r2()
    except RuntimeError as exc:
        raise WorkspaceError(503, "bad_input", str(exc)) from exc
    return _cached_r2_client(endpoint, bucket, access_key, secret_key)
