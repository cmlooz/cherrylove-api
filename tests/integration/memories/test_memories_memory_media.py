"""The stored file of a memory (REQ-F-MEM-08/10, ADR-007 §6, DEC-080)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from django.test import Client

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.media.media_factories import new_asset

pytestmark = pytest.mark.integration

SIZE = 100


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"f.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    MediaStorageRow(couple_id=couple.id, used_bytes=10 * SIZE).save(force_insert=True)
    return couple, author, partner


def _asset(
    couple: Couple, owner: User, *, kind: MediaKind = MediaKind.PHOTO, status: MediaStatus = MediaStatus.READY
) -> uuid.UUID:
    asset = replace(new_asset(couple, owner, size_bytes=SIZE), kind=kind, status=status)
    if status is MediaStatus.READY:
        asset = replace(asset, stored_bytes=SIZE, ready_at=CREATED_AT)
    else:
        asset = replace(asset, rejection_code=RejectionCode.UNDECODABLE)
    DjangoMediaAssetRepository().add(asset)
    return asset.id.value


def _stored(couple: Couple, media_id: uuid.UUID) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(CoupleId(couple.id), MediaId(media_id))
    assert found is not None
    return found


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _put(
    client: Client,
    user: User,
    memory_id: uuid.UUID,
    media_id: uuid.UUID,
    *,
    kind: str = "photo",
    description: str = "",
) -> Any:
    body = {"memory_date": "2026-10-31", "media_kind": kind, "media_id": str(media_id), "description": description}
    return client.put(f"/api/v1/memories/{memory_id}", body, content_type="application/json", headers=_bearer(user))


@pytest.mark.req("REQ-F-MEM-08", "REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_the_memory_keeps_exactly_the_file_it_uses(client: Client) -> None:
    couple, author, _ = _couple()
    first, second = _asset(couple, author), _asset(couple, author, kind=MediaKind.VIDEO)
    memory_id = uuid.uuid7()

    assert _put(client, author, memory_id, first).status_code == 201
    assert _stored(couple, first).attached_at is not None
    assert _put(client, author, memory_id, first).status_code == 200

    changed = _put(client, author, memory_id, second, kind="video")
    assert (changed.status_code, changed.json()["media_id"]) == (200, str(second))
    assert _stored(couple, first).status is MediaStatus.DELETED
    assert _stored(couple, second).status is MediaStatus.READY

    assert client.delete(f"/api/v1/memories/{memory_id}", headers=_bearer(author)).status_code == 204
    assert _stored(couple, second).status is MediaStatus.DELETED


@pytest.mark.req("DEC-080", "REQ-F-MEM-08")
@pytest.mark.django_db(transaction=True)
def test_a_refused_new_file_leaves_the_memory_and_its_file(client: Client) -> None:
    couple, author, partner = _couple()
    current, used = _asset(couple, author), _asset(couple, author)
    memory_id = uuid.uuid7()
    assert _put(client, author, memory_id, current).status_code == 201
    assert _put(client, author, uuid.uuid7(), used).status_code == 201

    rejected = _put(client, author, memory_id, _asset(couple, author, status=MediaStatus.REJECTED))
    assert (rejected.status_code, rejected.json()["code"]) == (409, "media_rejected")
    assert rejected.json()["params"] == {"rejection_code": "undecodable"}
    for media_id, kind in (
        (_asset(couple, author, kind=MediaKind.VIDEO), "photo"),
        (_asset(couple, author, kind=MediaKind.AUDIO), "photo"),
        (_asset(couple, partner), "photo"),
        (used, "photo"),
        (current, "video"),
    ):
        refused = _put(client, author, memory_id, media_id, kind=kind)
        assert refused.status_code == 400
        assert refused.json()["errors"] == [{"pointer": "/media_id", "code": "invalid_media"}]

    memory = client.get(f"/api/v1/memories/{memory_id}", headers=_bearer(author)).json()
    assert (memory["version"], memory["media_id"], memory["media_kind"]) == (1, str(current), "photo")
    assert _stored(couple, current).status is MediaStatus.READY


@pytest.mark.req("DEC-080", "REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_a_memory_whose_file_was_rejected_later_can_still_be_edited(client: Client) -> None:
    couple, author, _ = _couple()
    media_id = _asset(couple, author)
    memory_id = uuid.uuid7()
    assert _put(client, author, memory_id, media_id).status_code == 201
    rows = MediaAssetRow.objects.for_couple(CoupleId(couple.id)).filter(id=media_id)
    rows.update(status=MediaStatus.REJECTED.value, rejection_code=RejectionCode.UNDECODABLE.value)

    edited = _put(client, author, memory_id, media_id, description="still ours")

    assert (edited.status_code, edited.json()["version"]) == (200, 2)
