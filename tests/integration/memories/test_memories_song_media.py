"""The uploaded audio of a song (REQ-F-SONG-05/08, ADR-007 §6, DEC-080)."""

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
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.media.media_factories import new_asset

pytestmark = pytest.mark.integration

SIZE = 100
SPOTIFY = {"type": "spotify", "provider_ref": "track:4uLU6hMCjMI75M1A2tKUQC"}


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"a.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    MediaStorageRow(couple_id=couple.id, used_bytes=10 * SIZE).save(force_insert=True)
    return couple, author, partner


def _asset(
    couple: Couple, owner: User, *, kind: MediaKind = MediaKind.AUDIO, status: MediaStatus = MediaStatus.READY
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


def _upload(media_id: uuid.UUID) -> dict[str, str]:
    return {"type": "upload", "media_id": str(media_id)}


def _put(client: Client, user: User, song_id: uuid.UUID, source: dict[str, str]) -> Any:
    body = {"title": "Ours", "source": source}
    return client.put(f"/api/v1/songs/{song_id}", body, content_type="application/json", headers=_bearer(user))


@pytest.mark.req("REQ-F-SONG-05", "REQ-F-SONG-08")
@pytest.mark.django_db(transaction=True)
def test_the_song_keeps_exactly_the_file_it_uses(client: Client) -> None:
    couple, author, _ = _couple()
    first, second = _asset(couple, author), _asset(couple, author)
    song_id = uuid.uuid7()

    created = _put(client, author, song_id, _upload(first))
    assert (created.status_code, created.json()["source"]) == (201, _upload(first))
    assert _stored(couple, first).attached_at is not None
    assert _put(client, author, song_id, _upload(first)).status_code == 200

    assert _put(client, author, song_id, _upload(second)).status_code == 200
    assert _stored(couple, first).status is MediaStatus.DELETED
    assert _stored(couple, second).status is MediaStatus.READY

    assert _put(client, author, song_id, SPOTIFY).status_code == 200
    assert _stored(couple, second).status is MediaStatus.DELETED


@pytest.mark.req("REQ-F-SONG-08")
@pytest.mark.django_db(transaction=True)
def test_deleting_the_song_deletes_its_file(client: Client) -> None:
    couple, author, _ = _couple()
    media_id = _asset(couple, author)
    song_id = uuid.uuid7()
    assert _put(client, author, song_id, _upload(media_id)).status_code == 201

    assert client.delete(f"/api/v1/songs/{song_id}", headers=_bearer(author)).status_code == 204

    assert _stored(couple, media_id).status is MediaStatus.DELETED


@pytest.mark.req("DEC-080", "REQ-F-SONG-06")
@pytest.mark.django_db(transaction=True)
def test_a_refused_new_file_leaves_the_song_and_its_audio(client: Client) -> None:
    couple, author, partner = _couple()
    current, used = _asset(couple, author), _asset(couple, author)
    song_id = uuid.uuid7()
    assert _put(client, author, song_id, _upload(current)).status_code == 201
    assert _put(client, author, uuid.uuid7(), _upload(used)).status_code == 201

    rejected = _put(client, author, song_id, _upload(_asset(couple, author, status=MediaStatus.REJECTED)))
    assert (rejected.status_code, rejected.json()["code"]) == (409, "media_rejected")
    assert rejected.json()["params"] == {"rejection_code": "undecodable"}
    for media_id in (_asset(couple, author, kind=MediaKind.PHOTO), _asset(couple, partner), used):
        refused = _put(client, author, song_id, _upload(media_id))
        assert refused.status_code == 400
        assert refused.json()["errors"] == [{"pointer": "/source/media_id", "code": "invalid_media"}]

    song = client.get(f"/api/v1/songs/{song_id}", headers=_bearer(author)).json()
    assert (song["version"], song["source"]) == (1, _upload(current))
    assert _stored(couple, current).status is MediaStatus.READY
