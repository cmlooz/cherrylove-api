"""F4 phase test of memories (IMPL-API-001): a memory with a photo, a song and a place reaches the partner, and
deleting the place only unlinks it. Over HTTP with real PostgreSQL, object storage and `db_worker`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from django.conf import settings
from django.test import Client

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import make_couple, make_user
from tests.integration.media.test_media_journey import (
    _asset,
    _asset_objects,
    _bearer,
    _jpeg,
    _objects,
    _request,
    _run_worker,
    _upload,
)
from tests.integration.stack import s3_client

pytestmark = pytest.mark.integration

MEMORIES = "/api/v1/memories"
SONGS = "/api/v1/songs"
PLACES = "/api/v1/places"
TRACK_ID = "4uLU6hMCjMI75M1A2tKUQC"


@pytest.fixture
def members() -> Iterator[tuple[Couple, User, User]]:
    """A couple with both partners; what it leaves in the bucket is removed afterwards."""
    author, partner = (make_user(f"mj.{uuid.uuid4().hex}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    yield couple, author, partner
    client = s3_client()
    for prefix in (f"media/{couple.id}/", f"quarantine/{couple.id}/"):
        for key in _objects(prefix):
            client.delete_object(Bucket=settings.S3_BUCKET, Key=key)


def _create(client: Client, user: User, url: str, body: dict[str, object]) -> dict[str, Any]:
    response = client.put(url, body, content_type="application/json", headers=_bearer(user))
    assert response.status_code == 201, response.json()
    created: dict[str, Any] = response.json()
    return created


def _read(client: Client, user: User, url: str) -> dict[str, Any]:
    response = client.get(url, headers=_bearer(user))
    assert response.status_code == 200, response.json()
    body: dict[str, Any] = response.json()
    return body


@pytest.mark.req("REQ-F-MEM-01", "REQ-F-MEM-08", "REQ-F-SONG-05", "REQ-F-PLACE-01", "REQ-F-PLACE-05", "REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_a_memory_with_photo_song_and_place_reaches_the_partner_and_outlives_the_place(
    client: Client, members: tuple[Couple, User, User]
) -> None:
    couple, author, partner = members
    photo_content = _jpeg((0, 255, 0))

    # 1. The photo goes to storage and the real worker makes it ready.
    photo = _upload(client, author, "photo", photo_content)
    _run_worker(photo)
    asset = _asset(client, author, photo)
    assert (asset["status"], asset["variants"]) == ("ready", ["thumb_400", "display_1600"])

    # 2. A song from a Spotify link is kept in its short form.
    song_id = uuid.uuid7()
    link = f"https://open.spotify.com/track/{TRACK_ID}?si=0123456789abcdef"
    song = _create(
        client,
        author,
        f"{SONGS}/{song_id}",
        {"title": "Our song", "source": {"type": "spotify", "provider_ref": link}},
    )
    assert song["source"] == {"type": "spotify", "provider_ref": f"track:{TRACK_ID}"}

    # 3. A new place.
    place_id = uuid.uuid7()
    place_url = f"{PLACES}/{place_id}"
    _create(client, author, place_url, {"name": "Our bench", "latitude": 3.4372, "longitude": -76.5413})

    # 4. A memory with the three.
    memory_id = uuid.uuid7()
    memory_url = f"{MEMORIES}/{memory_id}"
    memory = _create(
        client,
        author,
        memory_url,
        {
            "memory_date": "2026-10-31",
            "media_kind": "photo",
            "media_id": str(photo),
            "song_id": str(song_id),
            "place_id": str(place_id),
        },
    )
    assert (memory["media_id"], memory["song_id"], memory["place_id"]) == (str(photo), str(song_id), str(place_id))
    assert memory["version"] == 1

    # 5. The partner finds it in the gallery and gets every file of it with one call.
    assert _read(client, partner, MEMORIES)["results"] == [memory]
    variants = ["original", *_asset(client, partner, photo)["variants"]]
    items = [{"media_id": str(photo), "variant": variant} for variant in variants]
    response = client.post(
        "/api/v1/media/urls", {"items": items}, content_type="application/json", headers=_bearer(partner)
    )
    assert response.status_code == 200, response.json()
    signed = response.json()["urls"]
    assert [(url["media_id"], url["variant"]) for url in signed] == [(str(photo), variant) for variant in variants]
    stored = _asset_objects(couple, photo)
    for url in signed:
        status, served = _request("GET", url["url"])
        assert (status, len(served)) == (200, stored[url["variant"]])
        if url["variant"] == "original":
            assert served == photo_content

    # 6. Song and place both point back at the memory.
    assert _read(client, partner, f"{SONGS}/{song_id}")["memory_ids"] == [str(memory_id)]
    assert _read(client, partner, place_url)["memory_ids"] == [str(memory_id)]
    places = _read(client, partner, PLACES)["results"]
    assert [(place["id"], place["memory_count"]) for place in places] == [(str(place_id), 1)]

    # 7. Deleting the place unlinks the memory and leaves the rest of it as it was.
    assert client.delete(place_url, headers=_bearer(author)).status_code == 204
    for user in (author, partner):
        kept = _read(client, user, memory_url)
        assert kept == {**memory, "place_id": None, "version": 2, "updated_at": kept["updated_at"]}
        assert client.get(place_url, headers=_bearer(user)).status_code == 404
        assert _read(client, user, PLACES)["results"] == []
