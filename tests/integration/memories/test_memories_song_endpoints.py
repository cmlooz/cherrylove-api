"""/api/v1/songs over HTTP with real PostgreSQL (REQ-F-SONG-01/03/05/06/08, REQ-N-LEG-01)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.interfaces.http.contract import contract
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_song_row

pytestmark = pytest.mark.integration

SONGS = "/api/v1/songs"
TRACK = "track:4uLU6hMCjMI75M1A2tKUQC"
VALID: dict[str, object] = {"title": "Our secret song", "source": {"type": "spotify", "provider_ref": TRACK}}


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"s.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _url(song_id: uuid.UUID) -> str:
    return f"{SONGS}/{song_id}"


def _put(client: Client, user: User, song_id: uuid.UUID, **changes: object) -> Any:
    return client.put(_url(song_id), {**VALID, **changes}, content_type="application/json", headers=_bearer(user))


def _get(client: Client, user: User, song_id: uuid.UUID) -> Any:
    return client.get(_url(song_id), headers=_bearer(user))


def _delete(client: Client, user: User, song_id: uuid.UUID) -> Any:
    return client.delete(_url(song_id), headers=_bearer(user))


def _audit(entity_id: uuid.UUID) -> list[tuple[str, str, str]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, outcome, changes::text FROM audit_event WHERE entity_id = %s ORDER BY id", [entity_id]
        )
        return [(action, outcome, changes) for action, outcome, changes in cursor.fetchall()]


def _contract_sources_and_titles() -> list[dict[str, Any]]:
    schemas = contract()["components"]["schemas"]
    examples = [*schemas["SongInput"]["examples"], *schemas["Song"]["examples"]]
    examples += [item for page in schemas["SongPage"]["examples"] for item in page["results"]]
    keys = ("title", "source", "note", "memory_ids")
    return [{key: example[key] for key in keys if example.get(key) is not None} for example in examples]


@pytest.mark.req("REQ-F-SONG-05")
@pytest.mark.django_db(transaction=True)
def test_every_song_example_of_the_contract_is_accepted(client: Client) -> None:
    couple, author, _ = _couple()
    bodies = _contract_sources_and_titles()
    # The memories the examples name must exist, and be the author's.
    for memory_id in {memory_id for body in bodies for memory_id in body.get("memory_ids", [])}:
        make_memory_row(couple, author, memory_id=uuid.UUID(memory_id))
    for body in bodies:
        response = client.put(_url(uuid.uuid7()), body, content_type="application/json", headers=_bearer(author))
        assert response.status_code == 201, response.json()
        assert response.json()["source"] == body["source"]
        assert response.json()["memory_ids"] == body.get("memory_ids", [])


@pytest.mark.req("REQ-F-SONG-05", "REQ-F-SONG-06")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("source", "stored"),
    [
        ({"type": "audio_url", "url": "https://example.com/a.mp3?k=1"}, None),
        ({"type": "spotify", "provider_ref": "spotify:track:4uLU6hMCjMI75M1A2tKUQC"}, TRACK),
        ({"type": "youtube", "provider_ref": "https://youtu.be/dQw4w9WgXcQ"}, "dQw4w9WgXcQ"),
        ({"type": "youtube", "provider_ref": "dQw4w9WgXcQ", "url": "ignored"}, "dQw4w9WgXcQ"),
    ],
)
def test_each_link_source_comes_back_in_its_stored_form(
    client: Client, source: dict[str, str], stored: str | None
) -> None:
    _, author, _ = _couple()
    expected = source if stored is None else {"type": source["type"], "provider_ref": stored}
    song_id = uuid.uuid7()
    assert _put(client, author, song_id, source=source).json()["source"] == expected
    assert _get(client, author, song_id).json()["source"] == expected


@pytest.mark.req("REQ-F-SONG-05", "REQ-F-SONG-08")
@pytest.mark.django_db(transaction=True)
def test_create_edit_view_and_delete(client: Client) -> None:
    couple, author, partner = _couple()
    song_id = uuid.uuid7()
    note = "  the night we met \n"

    created = _put(client, author, song_id, note=note)
    assert created.status_code == 201
    body = created.json()
    assert (body["id"], body["author_id"], body["version"]) == (str(song_id), str(author.id), 1)
    assert (body["title"], body["note"], body["memory_ids"]) == (VALID["title"], note, [])
    stored = SongRow.objects.for_couple(CoupleId(couple.id)).get(id=song_id)
    assert stored.note_enc is not None
    assert note.strip().encode() not in bytes(stored.note_enc)
    assert SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=song_id).entity_type == "song"

    same = _put(client, author, song_id, note=note, base_version=9)
    assert (same.status_code, same.json()["version"]) == (200, 1)
    assert _get(client, partner, song_id).json() == body

    edited = _put(client, author, song_id, title="Renamed song", note="")
    assert (edited.status_code, edited.json()["version"], edited.json()["note"]) == (200, 2, None)

    assert _delete(client, author, song_id).status_code == 204
    assert _delete(client, author, song_id).status_code == 204
    assert _get(client, author, song_id).status_code == 404
    gone = _put(client, author, song_id)
    assert (gone.status_code, gone.json()["code"]) == (410, "entity_deleted")
    assert _put(client, partner, song_id).status_code == 404

    assert SyncState.objects.get(couple_id=couple.id).last_seq == 3
    events = _audit(song_id)
    assert [(action, outcome) for action, outcome, _ in events] == [
        ("song.created", "success"),
        ("song.viewed", "success"),
        ("song.updated", "success"),
        ("song.deleted", "success"),
        ("song.updated", "rejected"),
        ("song.created", "rejected"),
    ]
    text = " ".join(changes for _, _, changes in events)
    for secret in (str(VALID["title"]), "Renamed song", "the night", "4uLU6hMCjMI75M1A2tKUQC"):
        assert secret not in text


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_only_the_author_writes_and_other_couples_see_nothing(client: Client) -> None:
    _, author, partner = _couple()
    _, stranger, _ = _couple()
    song_id = uuid.uuid7()
    assert _put(client, author, song_id).status_code == 201

    for response in (_put(client, partner, song_id), _delete(client, partner, song_id)):
        assert (response.status_code, response.json()["code"]) == (403, "not_author")
    for response in (
        _get(client, stranger, song_id),
        _put(client, stranger, song_id),
        _delete(client, stranger, song_id),
        _get(client, author, uuid.uuid7()),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")


@pytest.mark.req("REQ-F-SONG-06")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("changes", "errors"),
    [
        ({"title": "  "}, [("/title", "too_short")]),
        ({"title": "a" * 121}, [("/title", "too_long")]),
        ({"note": "a" * 4001}, [("/note", "too_long")]),
        ({"source": "spotify"}, [("/source", "invalid_type")]),
        ({"source": {}}, [("/source/type", "required")]),
        ({"source": {"type": "vinyl"}}, [("/source/type", "invalid_choice")]),
        ({"source": {"type": 1}}, [("/source/type", "invalid_choice")]),
        ({"source": {"type": "upload"}}, [("/source/media_id", "required")]),
        ({"source": {"type": "upload", "media_id": "x"}}, [("/source/media_id", "invalid_format")]),
        ({"source": {"type": "audio_url", "url": "not a url"}}, [("/source/url", "invalid_format")]),
        ({"source": {"type": "audio_url", "url": "https://a.co/" + "a" * 2048}}, [("/source/url", "too_long")]),
        ({"source": {"type": "audio_url", "url": "http://example.com/a"}}, [("/source/url", "not_https")]),
        (
            {"source": {"type": "spotify", "provider_ref": "4uLU6hMCjMI75M1A2tKUQC"}},
            [("/source/provider_ref", "unsupported_provider_url")],
        ),
        (
            {"title": "", "source": {"type": "youtube"}},
            [("/title", "too_short"), ("/source/provider_ref", "required")],
        ),
    ],
)
def test_invalid_input(client: Client, changes: dict[str, object], errors: list[tuple[str, str]]) -> None:
    _, author, _ = _couple()
    song_id = uuid.uuid7()
    response = _put(client, author, song_id, **changes)
    assert response.status_code == 400
    assert [(error["pointer"], error["code"]) for error in response.json()["errors"]] == errors
    assert _audit(song_id) == []


@pytest.mark.req("REQ-F-SONG-08")
@pytest.mark.django_db(transaction=True)
def test_delete_unlinks_the_memories_of_both_partners(client: Client) -> None:
    couple, author, partner = _couple()
    song = make_song_row(couple, author)
    mine = make_memory_row(couple, author, song_id=song.id)
    theirs = make_memory_row(couple, partner, song_id=song.id, version=3)
    deleted = make_memory_row(couple, author, song_id=song.id, deleted_at=CREATED_AT)

    assert _delete(client, author, song.id).status_code == 204

    rows = MemoryRow.objects.for_couple(CoupleId(couple.id)).values_list("song_id", "version")
    assert tuple(rows.get(id=mine.id)) == (None, 2)
    assert tuple(rows.get(id=theirs.id)) == (None, 4)
    assert tuple(rows.get(id=deleted.id)) == (song.id, 1)
    index = SyncEntityIndex.objects.filter(couple_id=couple.id).order_by("seq")
    assert [(row.entity_type, row.entity_id, row.author_id) for row in index] == [
        ("memory", mine.id, author.id),
        ("memory", theirs.id, partner.id),
        ("song", song.id, author.id),
    ]
    assert [(action, outcome) for action, outcome, _ in _audit(theirs.id)] == [("memory.updated", "success")]


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("count", [2, 20])
def test_the_list_costs_two_queries_however_many_songs(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries, count: int
) -> None:
    couple, author, _ = _couple()
    for _ in range(count):
        song = make_song_row(couple, author)
        make_memory_row(couple, author, song_id=song.id)
    headers = _bearer(author)  # issuing a token has its own queries
    assert client.get(SONGS, headers=headers).status_code == 200  # warms the cached actor

    with django_assert_num_queries(2):
        response = client.get(SONGS, headers=headers)

    assert [len(item["memory_ids"]) for item in response.json()["results"]] == [1] * count


@pytest.mark.req("REQ-F-SONG-01")
@pytest.mark.django_db(transaction=True)
def test_pages_hold_the_live_songs_of_both_partners_without_repeats(client: Client) -> None:
    couple, author, partner = _couple()
    other_couple, stranger, _ = _couple()
    songs = [make_song_row(couple, user) for user in (author, partner, author)]
    make_song_row(couple, author, deleted_at=CREATED_AT)
    make_song_row(other_couple, stranger)

    first = client.get(SONGS, {"limit": 2}, headers=_bearer(partner)).json()
    second = client.get(SONGS, {"limit": 2, "cursor": first["next_cursor"]}, headers=_bearer(partner)).json()

    found = [item["id"] for item in (*first["results"], *second["results"])]
    assert found == [str(song.id) for song in sorted(songs, key=lambda song: song.id, reverse=True)]
    assert second["next_cursor"] is None
    assert all(_audit(song.id) == [] for song in songs)
