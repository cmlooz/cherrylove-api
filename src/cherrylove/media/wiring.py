"""Composition root of the media module (ADR-002 §1): plain constructors, no DI library."""

from __future__ import annotations

from functools import cache

from django.conf import settings

from cherrylove.media.application.ports import ObjectStorage
from cherrylove.media.infrastructure.storage.s3 import S3ObjectStorage


@cache
def object_storage() -> ObjectStorage:
    """One per process, so its clients (and connection pools) are reused."""
    return S3ObjectStorage(
        endpoint=settings.S3_ENDPOINT,
        public_endpoint=settings.S3_PUBLIC_ENDPOINT,
        region=settings.S3_REGION,
        bucket=settings.S3_BUCKET,
        access_key=settings.S3_ACCESS_KEY,
        secret_key=settings.S3_SECRET_KEY,
    )
