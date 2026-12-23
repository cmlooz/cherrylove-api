"""`ObjectStorage` over the S3 API with boto3 (ADR-007 §2/§8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.client import Config
from botocore.exceptions import ClientError

from cherrylove.media.application.ports import PresignedPost
from cherrylove.media.domain.keys import require_asset_prefix

_CLIENT_CONFIG = Config(
    signature_version="s3v4",
    s3={"addressing_style": "path"},
    connect_timeout=5,
    read_timeout=30,
    retries={"mode": "standard", "total_max_attempts": 3},
)
_TRANSFER_CONFIG = TransferConfig(multipart_threshold=8 * 1024 * 1024)


class ObjectDeletionFailed(RuntimeError):
    """DeleteObjects answers 200 even when single objects fail."""


@dataclass(frozen=True, kw_only=True)
class S3ObjectStorage:
    endpoint: str
    public_endpoint: str
    region: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)

    @cached_property
    def _data(self) -> Any:
        return self._client(self.endpoint)

    @cached_property
    def _signer(self) -> Any:
        # Signing is local: this client never opens a connection, and the signature covers the public host.
        return self._client(self.public_endpoint)

    def _client(self, endpoint: str) -> Any:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=self.region,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            config=_CLIENT_CONFIG,
        )

    def presign_post(self, key: str, *, content_type: str, size_bytes: int, expires_in: timedelta) -> PresignedPost:
        # boto3 adds the bucket and key conditions itself.
        post: dict[str, Any] = self._signer.generate_presigned_post(
            Bucket=self.bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", size_bytes, size_bytes]],
            ExpiresIn=int(expires_in.total_seconds()),
        )
        return PresignedPost(url=post["url"], fields=dict(post["fields"]))

    def presign_get(self, key: str, *, expires_in: timedelta) -> str:
        url: str = self._signer.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=int(expires_in.total_seconds()),
        )
        return url

    def download(self, key: str, destination: Path) -> bool:
        try:
            self._data.download_file(self.bucket, key, str(destination), Config=_TRANSFER_CONFIG)
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("404", "NoSuchKey"):
                raise
            # A HEAD 404 does not say what is missing: a missing bucket must stay a retryable failure.
            self._data.head_bucket(Bucket=self.bucket)
            return False
        return True

    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None:
        self._data.upload_file(
            str(source),
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type, "CacheControl": cache_control},
            Config=_TRANSFER_CONFIG,
        )

    def delete_prefix(self, prefix: str) -> None:
        require_asset_prefix(prefix)
        # A page holds at most 1000 keys, which is also the DeleteObjects limit.
        for page in self._data.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if not objects:
                continue
            result = self._data.delete_objects(Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True})
            if errors := result.get("Errors"):
                codes = sorted({str(error.get("Code")) for error in errors})
                raise ObjectDeletionFailed(f"{len(errors)} objects were not deleted: {', '.join(codes)}")
