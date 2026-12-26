"""Media journey over HTTP with real PostgreSQL, object storage and `db_worker` (IMPL-API-001 step 14;
REQ-F-MEM-09/10, ADR-007 §2-§5, ADR-013 §2). No fakes and no direct calls to use cases.
"""

from __future__ import annotations

import http.client
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.db import connections
from django.test import Client
from django_tasks_db.models import DBTaskResult
from PIL import Image

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.orm import JobExecution
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import make_couple, make_user
from tests.integration.stack import s3_client

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
UPLOADS = "/api/v1/media/uploads"
ME = "/api/v1/me"


@pytest.fixture
def members() -> Iterator[tuple[Couple, User, User]]:
    """A couple with both partners; what it leaves in the bucket is removed afterwards."""
    first, second = (make_user(f"j.{uuid.uuid4().hex}@example.com") for _ in range(2))
    couple = make_couple(first, second)
    provision_sync_state(CoupleId(couple.id))
    yield couple, first, second
    client = s3_client()
    for prefix in (f"media/{couple.id}/", f"quarantine/{couple.id}/"):
        for key in _objects(prefix):
            client.delete_object(Bucket=settings.S3_BUCKET, Key=key)


def _objects(prefix: str) -> dict[str, int]:
    """Key and size of what storage really holds under `prefix`."""
    pages = s3_client().get_paginator("list_objects_v2").paginate(Bucket=settings.S3_BUCKET, Prefix=prefix)
    return {item["Key"]: item["Size"] for page in pages for item in page.get("Contents", [])}


def _asset_objects(couple: Couple, media_id: uuid.UUID) -> dict[str, int]:
    prefix = f"media/{couple.id}/{media_id}/"
    return {key.removeprefix(prefix): size for key, size in _objects(prefix).items()}


def _asset_bytes(couple: Couple, media_id: uuid.UUID) -> int:
    return sum(_asset_objects(couple, media_id).values())


def _quota(couple: Couple) -> tuple[int, int]:
    row = MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get()
    return row.used_bytes, row.reserved_bytes


def _jpeg(colour: tuple[int, int, int]) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (800, 600), colour).save(buffer, "JPEG")
    return buffer.getvalue()


def _request(method: str, url: str, body: bytes = b"", headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    """Plain HTTP call to storage that never raises on 4xx."""
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.netloc, timeout=10)
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    conn.request(method, path or "/", body=body, headers=headers or {})
    response = conn.getresponse()
    result = response.status, response.read()
    conn.close()
    return result


def _post_file(post: dict[str, Any], content: bytes) -> int:
    """Send `content` to the presigned POST as a browser form does; return the status storage gives."""
    boundary = uuid.uuid4().hex
    lines: list[bytes] = []
    for name, value in post["fields"].items():
        lines += [f"--{boundary}".encode(), f'Content-Disposition: form-data; name="{name}"'.encode(), b""]
        lines.append(value.encode())
    lines += [
        f"--{boundary}".encode(),
        b'Content-Disposition: form-data; name="file"; filename="upload.bin"',
        f"Content-Type: {post['fields']['Content-Type']}".encode(),
        b"",
        content,
        f"--{boundary}--".encode(),
        b"",
    ]
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    status, _ = _request("POST", post["url"], b"\r\n".join(lines), headers)
    return status


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _create(client: Client, user: User, media_id: uuid.UUID, kind: str, size: int) -> dict[str, Any]:
    body = {"media_id": str(media_id), "kind": kind, "content_type": "image/jpeg", "size_bytes": size}
    response = client.post(UPLOADS, body, content_type="application/json", headers=_bearer(user))
    assert response.status_code == 201
    post: dict[str, Any] = response.json()
    return post


def _upload(client: Client, user: User, kind: str, content: bytes) -> uuid.UUID:
    """Create, send the bytes to storage and complete; the asset then waits for the worker."""
    media_id = uuid.uuid7()
    post = _create(client, user, media_id, kind, len(content))
    assert _post_file(post, content) in (200, 201, 204)
    response = client.post(f"{UPLOADS}/{media_id}/complete", headers=_bearer(user))
    assert (response.status_code, response.json()["status"]) == (202, "pending")
    return media_id


def _asset(client: Client, user: User, media_id: uuid.UUID) -> dict[str, Any]:
    response = client.get(f"/api/v1/media/{media_id}", headers=_bearer(user))
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def _set_avatar(client: Client, user: User, media_id: uuid.UUID) -> None:
    body = {"avatar_media_id": str(media_id)}
    response = client.patch(ME, body, content_type="application/json", headers=_bearer(user))
    assert (response.status_code, response.json()["avatar_media_id"]) == (200, str(media_id))


def _partner_avatar(client: Client, user: User) -> str | None:
    response = client.get(ME, headers=_bearer(user))
    assert response.status_code == 200
    avatar: str | None = response.json()["partner"]["avatar_media_id"]
    return avatar


def _run_worker(*media_ids: uuid.UUID) -> None:
    """Drain the media queue with the real worker; no job of these assets may end in any way but succeeded."""
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings.test",
        "DB_NAME": str(connections["default"].settings_dict["NAME"]),
    }
    subprocess.run(
        [sys.executable, "manage.py", "db_worker", "--batch", "--no-startup-delay", "--queue-name", "media"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        timeout=60,
    )
    for media_id in media_ids:
        executions = JobExecution.objects.filter(idempotency_key__contains=str(media_id))
        assert {execution.status for execution in executions} == {"succeeded"}
        tasks = DBTaskResult.objects.filter(args_kwargs__args__2__contains=str(media_id))
        assert not tasks.filter(status="FAILED").exists()


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_avatar_and_photo_reach_the_partner_and_a_new_avatar_frees_the_old_one(
    client: Client, members: tuple[Couple, User, User]
) -> None:
    couple, ana, ben = members
    avatar_content, photo_content = _jpeg((255, 0, 0)), _jpeg((0, 255, 0))

    avatar = _upload(client, ana, "avatar", avatar_content)
    assert _asset(client, ana, avatar)["status"] == "pending"
    assert _quota(couple) == (0, len(avatar_content))

    _run_worker(avatar)

    assert _asset(client, ana, avatar) == {
        "id": str(avatar),
        "kind": "avatar",
        "status": "ready",
        "variants": ["avatar_256"],
        "rejection_code": None,
    }
    _set_avatar(client, ana, avatar)

    photo = _upload(client, ana, "photo", photo_content)
    _run_worker(photo)

    ready_photo = _asset(client, ben, photo)
    assert (ready_photo["status"], ready_photo["variants"]) == ("ready", ["thumb_400", "display_1600"])
    assert set(_asset_objects(couple, avatar)) == {"original", "avatar_256"}
    assert set(_asset_objects(couple, photo)) == {"original", "thumb_400", "display_1600"}
    assert _asset_objects(couple, avatar)["original"] == len(avatar_content)
    assert _asset_objects(couple, photo)["original"] == len(photo_content)
    assert _quota(couple) == (_asset_bytes(couple, avatar) + _asset_bytes(couple, photo), 0)

    assert _partner_avatar(client, ben) == str(avatar)
    items = [{"media_id": str(avatar), "variant": "avatar_256"}, {"media_id": str(photo), "variant": "original"}]
    response = client.post(
        "/api/v1/media/urls", {"items": items}, content_type="application/json", headers=_bearer(ben)
    )
    assert response.status_code == 200
    signed_avatar, signed_photo = response.json()["urls"]
    assert [(url["media_id"], url["variant"]) for url in (signed_avatar, signed_photo)] == [
        (str(avatar), "avatar_256"),
        (str(photo), "original"),
    ]
    status, served = _request("GET", signed_avatar["url"])
    assert (status, len(served)) == (200, _asset_objects(couple, avatar)["avatar_256"])
    assert _request("GET", signed_photo["url"]) == (200, photo_content)

    second = _upload(client, ana, "avatar", _jpeg((0, 0, 255)))
    _run_worker(second)
    old_bytes = _asset_bytes(couple, avatar)
    used_before = _asset_bytes(couple, avatar) + _asset_bytes(couple, photo) + _asset_bytes(couple, second)
    assert _quota(couple) == (used_before, 0)

    _set_avatar(client, ana, second)

    assert _asset(client, ana, avatar)["status"] == "deleted"
    assert _partner_avatar(client, ben) == str(second)
    assert _quota(couple) == (used_before - old_bytes, 0)

    _run_worker(avatar, second)

    assert _asset_objects(couple, avatar) == {}
    assert _quota(couple) == (_asset_bytes(couple, photo) + _asset_bytes(couple, second), 0)


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_storage_refuses_a_body_over_the_declared_size(client: Client, members: tuple[Couple, User, User]) -> None:
    couple, ana, _ = members
    content = _jpeg((255, 0, 0))
    post = _create(client, ana, uuid.uuid7(), "photo", len(content))

    status = _post_file(post, content + b"x")

    assert 400 <= status < 500, status
    assert _objects(f"quarantine/{couple.id}/") == {}
    # The upload was never completed: the reservation stays until it expires.
    assert _quota(couple) == (0, len(content))


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_text_declared_as_jpeg_is_rejected_by_the_worker(client: Client, members: tuple[Couple, User, User]) -> None:
    couple, ana, _ = members
    content = b"this is not a picture"
    media_id = _upload(client, ana, "photo", content)
    assert _quota(couple) == (0, len(content))

    _run_worker(media_id)

    asset = _asset(client, ana, media_id)
    assert (asset["status"], asset["rejection_code"], asset["variants"]) == ("rejected", "undecodable", [])
    assert _asset_objects(couple, media_id) == {}
    assert _quota(couple) == (0, 0)
