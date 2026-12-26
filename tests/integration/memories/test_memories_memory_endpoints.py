"""/api/v1/memories over HTTP with real PostgreSQL (REQ-F-MEM-01/07/08/10, REQ-F-SONG-07, REQ-N-LEG-01)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from django.db import connection
from django.test import Client

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaStatus
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.interfaces.http.contract import contract
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.media.media_factories import new_asset
from tests.integration.memories.memories_factories import make_memory_row, make_place_row, make_song_row

pytestmark = pytest.mark.integration

MEMORIES = "/api/v1/memories"
LINK = "https://example.com/photo.jpg"
VALID: dict[str, object] = {"memory_date": "2026-10-31", "media_kind": "photo", "external_url": LINK}


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"m.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _url(memory_id: uuid.UUID) -> str:
    return f"{MEMORIES}/{memory_id}"


def _send(client: Client, user: User, memory_id: uuid.UUID, body: dict[str, object]) -> Any:
    return client.put(_url(memory_id), body, content_type="application/json", headers=_bearer(user))


def _put(client: Client, user: User, memory_id: uuid.UUID, **changes: object) -> Any:
    return _send(client, user, memory_id, {**VALID, **changes})


def _get(client: Client, user: User, memory_id: uuid.UUID) -> Any:
    return client.get(_url(memory_id), headers=_bearer(user))


def _delete(client: Client, user: User, memory_id: uuid.UUID) -> Any:
    return client.delete(_url(memory_id), headers=_bearer(user))


def _errors(response: Any) -> list[tuple[str, str]]:
    return [(error["pointer"], error["code"]) for error in response.json()["errors"]]


def _audit(entity_id: uuid.UUID) -> list[tuple[str, str, str]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, outcome, changes::text FROM audit_event WHERE entity_id = %s ORDER BY id", [entity_id]
        )
        return [(action, outcome, changes) for action, outcome, changes in cursor.fetchall()]


@pytest.mark.req("REQ-F-MEM-07", "REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_create_edit_view_and_delete(client: Client) -> None:
    couple, author, partner = _couple()
    memory_id = uuid.uuid7()
    words, url = "  the night we met \n", "https://example.com/secret-picture.jpg"

    created = _put(client, author, memory_id, description=words, external_url=url)
    assert created.status_code == 201, created.json()
    body = created.json()
    assert (body["id"], body["author_id"], body["version"]) == (str(memory_id), str(author.id), 1)
    assert (body["memory_date"], body["media_kind"], body["media_id"]) == ("2026-10-31", "photo", None)
    assert (body["external_url"], body["description"]) == (url, words)
    assert (body["song_id"], body["place_id"]) == (None, None)
    stored = MemoryRow.objects.for_couple(CoupleId(couple.id)).get(id=memory_id)
    assert stored.description_enc is not None
    assert words.strip().encode() not in bytes(stored.description_enc)
    assert SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=memory_id).entity_type == "memory"

    same = _put(client, author, memory_id, description=words, external_url=url, base_version=9)
    assert (same.status_code, same.json()["version"]) == (200, 1)
    assert _get(client, partner, memory_id).json() == body

    edited = _put(client, author, memory_id, external_url=url, description="")
    assert (edited.status_code, edited.json()["version"], edited.json()["description"]) == (200, 2, None)

    assert _delete(client, author, memory_id).status_code == 204
    assert _delete(client, author, memory_id).status_code == 204
    assert _get(client, author, memory_id).status_code == 404
    gone = _put(client, author, memory_id)
    assert (gone.status_code, gone.json()["code"]) == (410, "entity_deleted")
    assert _put(client, partner, memory_id).status_code == 404

    assert SyncState.objects.get(couple_id=couple.id).last_seq == 3
    events = _audit(memory_id)
    assert [(action, outcome) for action, outcome, _ in events] == [
        ("memory.created", "success"),
        ("memory.viewed", "success"),
        ("memory.updated", "success"),
        ("memory.deleted", "success"),
        ("memory.updated", "rejected"),
        ("memory.created", "rejected"),
    ]
    text = " ".join(changes for _, _, changes in events)
    assert "2026-10-31" in text
    for secret in ("the night", "secret-picture"):
        assert secret not in text


@pytest.mark.req("REQ-F-MEM-08")
@pytest.mark.django_db(transaction=True)
def test_the_contract_example_is_accepted(client: Client) -> None:
    couple, author, _ = _couple()
    MediaStorageRow(couple_id=couple.id, used_bytes=1000).save(force_insert=True)
    asset = replace(new_asset(couple, author), status=MediaStatus.READY, stored_bytes=100, ready_at=CREATED_AT)
    DjangoMediaAssetRepository().add(asset)
    [example] = contract()["components"]["schemas"]["MemoryInput"]["examples"]
    body = {**example, "media_id": str(asset.id), "place_id": str(make_place_row(couple, author).id)}

    response = _send(client, author, uuid.uuid7(), body)

    assert response.status_code == 201, response.json()
    assert (response.json()["media_id"], response.json()["place_id"]) == (body["media_id"], body["place_id"])


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_only_the_author_writes_and_other_couples_see_nothing(client: Client) -> None:
    _, author, partner = _couple()
    _, stranger, _ = _couple()
    memory_id = uuid.uuid7()
    assert _put(client, author, memory_id).status_code == 201

    for response in (_put(client, partner, memory_id), _delete(client, partner, memory_id)):
        assert (response.status_code, response.json()["code"]) == (403, "not_author")
    for response in (
        _get(client, stranger, memory_id),
        _put(client, stranger, memory_id),
        _delete(client, stranger, memory_id),
        _get(client, author, uuid.uuid7()),
        _delete(client, author, uuid.uuid7()),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_every_operation_needs_a_token(client: Client) -> None:
    url = _url(uuid.uuid7())
    for response in (
        client.get(MEMORIES),
        client.get(url),
        client.put(url, VALID, content_type="application/json"),
        client.delete(url),
    ):
        assert response.status_code == 401


@pytest.mark.req("REQ-F-MEM-08")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("body", "errors"),
    [
        ({"memory_date": "2026-10-31", "media_kind": "photo"}, [("", "exactly_one_required")]),
        ({**VALID, "media_id": str(uuid.uuid7())}, [("", "exactly_one_required")]),
        ({}, [("/memory_date", "required"), ("/media_kind", "required")]),
        ({**VALID, "memory_date": "31/10/2026"}, [("/memory_date", "invalid_format")]),
        ({**VALID, "media_kind": "audio"}, [("/media_kind", "invalid_choice")]),
        ({**VALID, "media_id": None}, [("/media_id", "null_not_allowed")]),
        ({**VALID, "description": None}, [("/description", "null_not_allowed")]),
        ({**VALID, "description": "a" * 4001}, [("/description", "too_long")]),
        ({**VALID, "external_url": ""}, [("/external_url", "too_short")]),
        ({**VALID, "external_url": "not a url"}, [("/external_url", "invalid_format")]),
        ({**VALID, "external_url": "https://a.co/" + "a" * 2048}, [("/external_url", "too_long")]),
        ({**VALID, "external_url": "http://example.com/a"}, [("/external_url", "not_https")]),
        ({**VALID, "song_id": "x"}, [("/song_id", "invalid_format")]),
    ],
)
def test_invalid_input(client: Client, body: dict[str, object], errors: list[tuple[str, str]]) -> None:
    _, author, _ = _couple()
    memory_id = uuid.uuid7()
    response = _send(client, author, memory_id, body)
    assert response.status_code == 400
    assert _errors(response) == errors
    assert _audit(memory_id) == []


@pytest.mark.req("REQ-F-SONG-07")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("field", ["song_id", "place_id"])
def test_every_unusable_link_gets_the_same_answer(client: Client, field: str) -> None:
    couple, author, partner = _couple()
    other, stranger, _ = _couple()
    make = make_song_row if field == "song_id" else make_place_row
    targets = [
        uuid.uuid7(),
        make(other, stranger).id,
        make(couple, author, deleted_at=CREATED_AT).id,
        make(couple, partner, deleted_at=CREATED_AT).id,
    ]
    memory_id = uuid.uuid7()

    answers = []
    for target in targets:
        response = _put(client, author, memory_id, **{field: str(target)})
        assert response.status_code == 400
        assert _errors(response) == [(f"/{field}", "invalid_reference")]
        answers.append({key: value for key, value in response.json().items() if key != "request_id"})

    assert answers == [answers[0]] * len(targets)
    assert not MemoryRow.objects.for_couple(CoupleId(couple.id)).filter(id=memory_id).exists()
    assert [(action, outcome) for action, outcome, _ in _audit(memory_id)] == [("memory.created", "rejected")] * 4


@pytest.mark.req("REQ-F-SONG-07", "REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_the_partner_links_are_accepted_and_keep_their_version(client: Client) -> None:
    couple, author, partner = _couple()
    song, place = make_song_row(couple, partner), make_place_row(couple, partner)
    memory_id = uuid.uuid7()

    created = _put(client, author, memory_id, song_id=str(song.id), place_id=str(place.id))
    assert created.status_code == 201, created.json()
    assert (created.json()["song_id"], created.json()["place_id"]) == (str(song.id), str(place.id))

    unlinked = _put(client, author, memory_id, song_id=None, place_id=None)
    assert (unlinked.status_code, unlinked.json()["song_id"], unlinked.json()["version"]) == (200, None, 2)
    assert _put(client, author, memory_id, song_id=str(song.id)).status_code == 200
    assert _delete(client, author, memory_id).status_code == 204

    couple_id = CoupleId(couple.id)
    assert SongRow.objects.for_couple(couple_id).get(id=song.id).version == 1
    assert PlaceRow.objects.for_couple(couple_id).get(id=place.id).version == 1


@pytest.mark.req("REQ-F-MEM-07")
@pytest.mark.django_db(transaction=True)
def test_a_bad_cursor_is_a_validation_error(client: Client) -> None:
    couple, author, _ = _couple()
    make_memory_row(couple, author)
    response = client.get(MEMORIES, {"cursor": "nope"}, headers=_bearer(author))
    assert response.status_code == 400
    assert [error["code"] for error in response.json()["errors"]] == ["invalid_cursor"]
