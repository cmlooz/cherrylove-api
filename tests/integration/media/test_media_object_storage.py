"""S3 adapter against the local S3 server (DEC-037 spike, DEC-047: Versity).

Every case below is a rule from ADR-007 §2 (storage itself enforces size and type), §5 (short signed GET) and
§7 (private bucket, CORS for one origin). They started as the F0.1 presigned POST acceptance test.
"""

from __future__ import annotations

import http.client
import os
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.conf import settings

from cherrylove.media.application.ports import PresignedPost
from cherrylove.media.domain.keys import MediaId, Variant, asset_prefix, quarantine_key, variant_key
from cherrylove.media.infrastructure.storage.s3 import S3ObjectStorage
from cherrylove.shared.domain.ids import CoupleId
from tests.fakes.clock import FixedClock, SequentialIdGenerator
from tests.integration.stack import s3_client, s3_endpoint

pytestmark = pytest.mark.integration

WEB_ORIGIN = "http://localhost:5173"
OTHER_ORIGIN = "http://evil.example"
SIZE = 512
MAX_BYTES = 1024
CONTENT_TYPE = "image/jpeg"
CACHE_CONTROL = "private, max-age=31536000, immutable"
EXPIRES_IN = timedelta(minutes=15)
IDS = SequentialIdGenerator(FixedClock())


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


def _request(method: str, url: str, body: bytes = b"", headers: dict[str, str] | None = None) -> Response:
    """Plain HTTP call that never raises on 4xx (status is the assertion)."""
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.netloc, timeout=10)
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    conn.request(method, path or "/", body=body, headers=headers or {})
    raw = conn.getresponse()
    result = Response(raw.status, {k.lower(): v for k, v in raw.getheaders()}, raw.read())
    conn.close()
    return result


def _multipart(fields: dict[str, str], content: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    lines: list[bytes] = []
    for key, value in fields.items():
        lines += [
            f"--{boundary}".encode(),
            f'Content-Disposition: form-data; name="{key}"'.encode(),
            b"",
            value.encode(),
        ]
    lines += [
        f"--{boundary}".encode(),
        b'Content-Disposition: form-data; name="file"; filename="upload.bin"',
        f"Content-Type: {content_type}".encode(),
        b"",
        content,
        f"--{boundary}--".encode(),
        b"",
    ]
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def _adapter(bucket: str, endpoint: str, public_endpoint: str) -> S3ObjectStorage:
    return S3ObjectStorage(
        endpoint=endpoint,
        public_endpoint=public_endpoint,
        region=settings.S3_REGION,
        bucket=bucket,
        access_key=settings.S3_ACCESS_KEY,
        secret_key=settings.S3_SECRET_KEY,
    )


@dataclass
class Storage:
    endpoint: str
    client: Any
    bucket: str
    adapter: S3ObjectStorage
    tmp_path: Path

    def presigned_post(self, key: str, *, size: int = SIZE, expires_in: timedelta = EXPIRES_IN) -> PresignedPost:
        return self.adapter.presign_post(key, content_type=CONTENT_TYPE, size_bytes=size, expires_in=expires_in)

    def upload(self, post: PresignedPost, content: bytes, *, content_type: str = CONTENT_TYPE) -> Response:
        fields = dict(post.fields)
        fields["Content-Type"] = content_type
        body, header = _multipart(fields, content, content_type)
        return _request("POST", post.url, body, {"Content-Type": header})

    def put(self, key: str, content: bytes) -> None:
        source = self.tmp_path / "source"
        source.write_bytes(content)
        self.adapter.upload(source, key, content_type=CONTENT_TYPE, cache_control=CACHE_CONTROL)

    def object_keys(self) -> set[str]:
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket)
        return {item["Key"] for page in pages for item in page.get("Contents", [])}

    def exists(self, key: str) -> bool:
        return key in self.object_keys()


@pytest.fixture
def storage(tmp_path: Path) -> Iterator[Storage]:
    client = s3_client()
    bucket = f"acceptance-{uuid.uuid4().hex[:12]}"
    client.create_bucket(Bucket=bucket)
    endpoint = s3_endpoint()
    storage = Storage(endpoint, client, bucket, _adapter(bucket, endpoint, endpoint), tmp_path)
    yield storage
    for key in storage.object_keys():
        storage.adapter.delete_prefix(key)
    client.delete_bucket(Bucket=bucket)


def _ids() -> tuple[CoupleId, MediaId]:
    return CoupleId(IDS.new()), MediaId(IDS.new())


def _key() -> str:
    return quarantine_key(*_ids())


@pytest.mark.req("REQ-N-SEC-06")
def test_valid_upload_is_accepted(storage: Storage) -> None:
    key = _key()
    response = storage.upload(storage.presigned_post(key), b"x" * SIZE)
    assert response.status in (200, 201, 204), response.body
    assert storage.exists(key)


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.parametrize("size", [0, MAX_BYTES + 1], ids=["empty", "too_large"])
def test_size_outside_content_length_range_is_rejected_by_storage(storage: Storage, size: int) -> None:
    key = _key()
    response = storage.upload(storage.presigned_post(key, size=MAX_BYTES), b"x" * size)
    assert 400 <= response.status < 500, response.status
    assert not storage.exists(key)


@pytest.mark.req("REQ-N-SEC-06")
def test_wrong_content_type_is_rejected(storage: Storage) -> None:
    key = _key()
    response = storage.upload(storage.presigned_post(key), b"x" * SIZE, content_type="text/html")
    assert 400 <= response.status < 500, response.status
    assert not storage.exists(key)


@pytest.mark.req("REQ-N-SEC-06")
def test_expired_policy_is_rejected(storage: Storage) -> None:
    key = _key()
    post = storage.presigned_post(key, expires_in=timedelta(seconds=1))
    time.sleep(3)
    response = storage.upload(post, b"x" * SIZE)
    assert 400 <= response.status < 500, response.status
    assert not storage.exists(key)


@pytest.mark.req("REQ-N-SEC-06")
def test_signed_get_works_then_expires(storage: Storage) -> None:
    key = _key()
    storage.put(key, b"payload")
    url = storage.adapter.presign_get(key, expires_in=timedelta(seconds=2))
    first = _request("GET", url)
    assert first.status == 200
    assert first.body == b"payload"
    time.sleep(4)
    assert 400 <= _request("GET", url).status < 500


@pytest.mark.req("REQ-N-SEC-06")
def test_bucket_cors_allows_only_the_web_origin(storage: Storage) -> None:
    storage.client.put_bucket_cors(
        Bucket=storage.bucket,
        CORSConfiguration={
            "CORSRules": [
                {
                    "AllowedOrigins": [WEB_ORIGIN],
                    "AllowedMethods": ["POST", "GET"],
                    "AllowedHeaders": ["*"],
                    "MaxAgeSeconds": 600,
                }
            ]
        },
    )
    url = f"{storage.endpoint}/{storage.bucket}"

    def preflight(origin: str) -> Response:
        return _request(
            "OPTIONS",
            url,
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
        )

    allowed = preflight(WEB_ORIGIN)
    assert allowed.headers.get("access-control-allow-origin") == WEB_ORIGIN, allowed.headers
    denied = preflight(OTHER_ORIGIN)
    assert "access-control-allow-origin" not in denied.headers, denied.headers


@pytest.mark.req("REQ-N-SEC-06")
def test_bucket_is_private_by_default(storage: Storage) -> None:
    key = _key()
    storage.put(key, b"secret")
    base = f"{storage.endpoint}/{storage.bucket}"
    assert _request("GET", f"{base}/{key}").status in (401, 403)
    assert _request("GET", f"{base}?list-type=2").status in (401, 403)


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.parametrize("size", [SIZE - 1, SIZE + 1], ids=["one_less", "one_more"])
def test_size_is_pinned_to_the_exact_byte(storage: Storage, size: int) -> None:
    key = _key()
    response = storage.upload(storage.presigned_post(key), b"x" * size)
    assert 400 <= response.status < 500, response.status
    assert not storage.exists(key)


@pytest.mark.req("REQ-N-SEC-06")
def test_client_urls_are_signed_for_the_public_host() -> None:
    adapter = _adapter("bucket", "http://s3.internal:9000", "https://files.example.test")
    post = adapter.presign_post(_key(), content_type=CONTENT_TYPE, size_bytes=SIZE, expires_in=EXPIRES_IN)
    assert urlsplit(post.url).netloc == "files.example.test"
    assert urlsplit(adapter.presign_get(_key(), expires_in=EXPIRES_IN)).netloc == "files.example.test"


@pytest.mark.req("REQ-N-SEC-06")
def test_a_multipart_sized_file_round_trips(storage: Storage) -> None:
    key, content = _key(), os.urandom(9 * 1024 * 1024)
    storage.put(key, content)
    target = storage.tmp_path / "target"
    assert storage.adapter.download(key, target) is True
    assert target.read_bytes() == content


@pytest.mark.req("REQ-N-SEC-06")
def test_upload_headers_come_back_in_the_signed_get(storage: Storage) -> None:
    key = _key()
    storage.put(key, b"payload")
    response = _request("GET", storage.adapter.presign_get(key, expires_in=EXPIRES_IN))
    assert response.status == 200
    assert response.headers["content-type"] == CONTENT_TYPE
    assert response.headers["cache-control"] == CACHE_CONTROL


@pytest.mark.req("REQ-N-SEC-06")
def test_download_of_a_missing_key_is_false(storage: Storage) -> None:
    target = storage.tmp_path / "target"
    assert storage.adapter.download(_key(), target) is False
    assert not target.exists()


@pytest.mark.req("REQ-N-SEC-06")
def test_delete_prefix_removes_only_that_asset_and_can_be_repeated(storage: Storage) -> None:
    couple, media = _ids()
    other = MediaId(IDS.new())
    for variant in (Variant.ORIGINAL, Variant.THUMB_400):
        storage.put(variant_key(couple, media, variant), b"mine")
    kept = {variant_key(couple, other, Variant.ORIGINAL), quarantine_key(couple, media)}
    for key in kept:
        storage.put(key, b"kept")
    storage.adapter.delete_prefix(asset_prefix(couple, media))
    storage.adapter.delete_prefix(asset_prefix(couple, media))
    assert storage.object_keys() == kept


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.parametrize("prefix", ["", "media/", "media/couple/"], ids=["empty", "root", "couple"])
def test_delete_prefix_refuses_an_empty_or_shallow_prefix(storage: Storage, prefix: str) -> None:
    key = variant_key(*_ids(), Variant.ORIGINAL)
    storage.put(key, b"kept")
    with pytest.raises(ValueError, match="one asset"):
        storage.adapter.delete_prefix(prefix)
    assert storage.exists(key)
