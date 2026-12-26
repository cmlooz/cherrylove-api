"""Prefix deletion of the S3 adapter over a fake client (IMPL-API-001 F4.8; REQ-F-MEM-09, ADR-007 §8)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from cherrylove.media.infrastructure.storage.s3 import ObjectDeletionFailed, S3ObjectStorage

PREFIX = "media/couple/asset/"


@dataclass
class FakeS3Client:
    """Lists in pages of 1000 keys and answers each DeleteObjects call, as S3 does."""

    keys: list[str]
    errors: list[dict[str, str]] = field(default_factory=list)
    deletions: list[list[str]] = field(default_factory=list)

    def get_paginator(self, operation: str) -> FakeS3Client:
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str, Prefix: str) -> Iterator[dict[str, Any]]:  # noqa: N803 - boto3 names
        listed = [key for key in self.keys if key.startswith(Prefix)]
        for start in range(0, len(listed), 1000):
            yield {"Contents": [{"Key": key} for key in listed[start : start + 1000]]}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:  # noqa: N803 - boto3 names
        self.deletions.append([item["Key"] for item in Delete["Objects"]])
        return {"Errors": self.errors} if self.errors else {}


def _storage(monkeypatch: pytest.MonkeyPatch, client: FakeS3Client) -> S3ObjectStorage:
    storage = S3ObjectStorage(
        endpoint="http://storage.invalid",
        public_endpoint="http://storage.invalid",
        region="us-east-1",
        bucket="bucket",
        access_key="access",
        secret_key="secret",
    )
    # `_data` is a cached property: the instance dictionary wins over building a real client.
    monkeypatch.setitem(storage.__dict__, "_data", client)
    return storage


@pytest.mark.req("REQ-F-MEM-09")
def test_more_than_a_page_of_objects_is_deleted_in_two_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = [f"{PREFIX}{index}" for index in range(1001)]
    client = FakeS3Client([*keys, "media/couple/other/0"])

    _storage(monkeypatch, client).delete_prefix(PREFIX)

    assert client.deletions == [keys[:1000], keys[1000:]]


@pytest.mark.req("REQ-F-MEM-09")
def test_objects_that_were_not_deleted_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    errors = [{"Key": f"{PREFIX}0", "Code": "AccessDenied"}, {"Key": f"{PREFIX}1", "Code": "InternalError"}]
    client = FakeS3Client([f"{PREFIX}0", f"{PREFIX}1"], errors=errors)

    with pytest.raises(ObjectDeletionFailed, match="2 objects were not deleted: AccessDenied, InternalError"):
        _storage(monkeypatch, client).delete_prefix(PREFIX)
