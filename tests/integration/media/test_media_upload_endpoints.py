"""POST /api/v1/media/uploads and .../complete (IMPL-API-001 F4.4; REQ-F-MEM-09/10, DEC-065)."""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django_tasks_db.models import DBTaskResult

from cherrylove.backoffice.application.public import media_limits
from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaAsset, RejectionCode
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.application.job_queue import Payload
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.django_job_queue import DjangoJobQueue
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user

pytestmark = pytest.mark.integration

URL = "/api/v1/media/uploads"


def _couple() -> tuple[Couple, User, User]:
    owner, partner = (make_user(f"u.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(owner, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, owner, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _create(client: Client, user: User, media_id: uuid.UUID, **changes: object) -> Any:
    body = {"media_id": str(media_id), "kind": "photo", "content_type": "image/jpeg", "size_bytes": 100, **changes}
    return client.post(URL, body, content_type="application/json", headers=_bearer(user))


def _complete(client: Client, user: User, media_id: uuid.UUID) -> Any:
    return client.post(f"{URL}/{media_id}/complete", headers=_bearer(user))


def _reserved(couple: Couple) -> int:
    return MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get().reserved_bytes


def _exists(couple: Couple, media_id: uuid.UUID) -> bool:
    return MediaAssetRow.objects.for_couple(CoupleId(couple.id)).filter(id=media_id).exists()


def _stored(couple: Couple, media_id: uuid.UUID) -> MediaAsset:
    asset = DjangoMediaAssetRepository().get(CoupleId(couple.id), MediaId(media_id))
    assert asset is not None
    return asset


def _jobs(media_id: uuid.UUID) -> int:
    return DBTaskResult.objects.filter(args_kwargs__args__2=f"media.validate:{media_id}").count()


def _audited(media_id: uuid.UUID) -> list[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT action, outcome FROM audit_event WHERE entity_id = %s ORDER BY id", [media_id])
        return [(action, outcome) for action, outcome in cursor.fetchall()]


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_create_returns_a_presigned_post_and_a_repeat_does_not_reserve_again(client: Client) -> None:
    couple, owner, _ = _couple()
    media_id = uuid.uuid7()

    for _ in range(2):
        response = _create(client, owner, media_id)
        assert response.status_code == 201
        body = response.json()
        assert set(body) == {"url", "fields", "expires_at"}
        assert body["fields"]["key"] == f"quarantine/{couple.id}/{media_id}"
        assert body["fields"]["Content-Type"] == "image/jpeg"

    assert _reserved(couple) == 100
    assert _audited(media_id) == [("media.upload_started", "success")]


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_over_the_file_limit_is_409_and_keeps_no_row(client: Client) -> None:
    couple, owner, _ = _couple()
    media_id = uuid.uuid7()
    limit = media_limits().photo_bytes

    response = _create(client, owner, media_id, size_bytes=limit + 1)

    assert response.status_code == 409
    assert (response.json()["code"], response.json()["params"]) == ("file_too_large", {"limit_bytes": limit})
    assert not _exists(couple, media_id)
    assert _audited(media_id) == [("media.upload_started", "rejected")]


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_over_the_quota_is_409_and_keeps_no_row(client: Client) -> None:
    couple, owner, _ = _couple()
    MediaStorageRow(couple_id=couple.id, limit_bytes=50).save(force_insert=True)
    media_id = uuid.uuid7()

    response = _create(client, owner, media_id)

    assert response.status_code == 409
    assert (response.json()["code"], response.json()["params"]) == ("quota_exceeded", {"limit_bytes": 50})
    assert not _exists(couple, media_id)
    assert _reserved(couple) == 0


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
def test_every_used_id_gives_the_same_400(client: Client) -> None:
    couple, owner, partner = _couple()
    _, stranger, _ = _couple()
    assets = DjangoMediaAssetRepository()
    pending, completed, ready, rejected, deleted, theirs, foreign = (uuid.uuid7() for _ in range(7))
    for media_id in (pending, completed, ready, rejected, deleted):
        assert _create(client, owner, media_id).status_code == 201
    assert _create(client, partner, theirs).status_code == 201
    assert _create(client, stranger, foreign).status_code == 201
    assert _complete(client, owner, completed).status_code == 202
    assets.save(_stored(couple, ready).mark_ready(stored_bytes=100, variants=(), now=CREATED_AT))
    assets.save(_stored(couple, rejected).reject(RejectionCode.SIZE_MISMATCH, now=CREATED_AT))
    assets.save(_stored(couple, deleted).delete(now=CREATED_AT))

    responses = [_create(client, owner, pending, size_bytes=101)]
    responses += [_create(client, owner, media_id) for media_id in (completed, ready, rejected, deleted)]
    responses += [_create(client, owner, theirs), _create(client, owner, foreign)]

    bodies = []
    for response in responses:
        assert response.status_code == 400
        body = response.json()
        del body["request_id"]
        bodies.append(body)
    assert bodies[0]["errors"] == [{"pointer": "/media_id", "code": "invalid_media"}]
    assert all(body == bodies[0] for body in bodies)


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_bad_input_and_no_credentials(client: Client) -> None:
    _, owner, _ = _couple()

    wrong_type = _create(client, owner, uuid.uuid7(), content_type="video/mp4")
    assert wrong_type.status_code == 400
    assert wrong_type.json()["errors"] == [{"pointer": "/content_type", "code": "invalid_choice"}]
    assert _create(client, owner, uuid.uuid4()).json()["errors"][0]["pointer"] == "/media_id"
    assert client.post(URL, {}, content_type="application/json").status_code == 401
    assert client.post(f"{URL}/{uuid.uuid7()}/complete").status_code == 401


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_complete_enqueues_once_for_the_owner_only(client: Client) -> None:
    couple, owner, partner = _couple()
    media_id = uuid.uuid7()
    assert _create(client, owner, media_id).status_code == 201

    assert _complete(client, partner, media_id).status_code == 404
    assert _complete(client, owner, uuid.uuid7()).status_code == 404
    for _ in range(2):
        response = _complete(client, owner, media_id)
        assert response.status_code == 202
        assert response.json() == {
            "id": str(media_id),
            "kind": "photo",
            "status": "pending",
            "variants": [],
            "rejection_code": None,
        }

    assert _jobs(media_id) == 1
    assert _stored(couple, media_id).completed_at is not None


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_complete_of_a_rejected_asset_is_409(client: Client) -> None:
    couple, owner, _ = _couple()
    media_id = uuid.uuid7()
    assert _create(client, owner, media_id).status_code == 201
    DjangoMediaAssetRepository().save(_stored(couple, media_id).reject(RejectionCode.OBJECT_MISSING, now=CREATED_AT))

    response = _complete(client, owner, media_id)

    assert response.status_code == 409
    assert response.json()["code"] == "media_rejected"
    assert response.json()["params"] == {"rejection_code": "object_missing"}


@pytest.mark.req("REQ-F-SYNC-07")
@pytest.mark.django_db(transaction=True)
def test_a_failed_enqueue_leaves_neither_job_nor_completion(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    couple, owner, _ = _couple()
    media_id = uuid.uuid7()
    assert _create(client, owner, media_id).status_code == 201
    enqueue = DjangoJobQueue.enqueue

    def broken(self: DjangoJobQueue, job: str, payload: Payload, **options: Any) -> None:
        enqueue(self, job, payload, **options)
        raise RuntimeError("the queue is down")

    monkeypatch.setattr(DjangoJobQueue, "enqueue", broken)

    assert _complete(client, owner, media_id).status_code == 500
    assert _jobs(media_id) == 0
    assert _stored(couple, media_id).completed_at is None


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_parallel_creates_with_one_id_reserve_once() -> None:
    couple, owner, _ = _couple()
    media_id = uuid.uuid7()
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def create() -> None:
        try:
            barrier.wait(timeout=10)
            statuses.append(_create(Client(), owner, media_id).status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=create) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert statuses == [201, 201]
    assert _reserved(couple) == 100
    assert _audited(media_id) == [("media.upload_started", "success")]
