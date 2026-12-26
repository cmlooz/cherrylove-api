"""`memory_ids` of PUT /songs/{song_id} with real PostgreSQL (REQ-F-SONG-03/06/07; DEC-073, 082, 083, 084, 087)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_song_row

pytestmark = pytest.mark.integration

# The content of `make_song_row`, so a request with it changes only links.
SAME: dict[str, object] = {
    "title": "Our song",
    "source": {"type": "spotify", "provider_ref": "track:4uLU6hMCjMI75M1A2tKUQC"},
}


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"l.{uuid.uuid4().hex}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _put(client: Client, user: User, song_id: uuid.UUID, memory_ids: list[uuid.UUID], **changes: object) -> Any:
    body = {**SAME, "memory_ids": [str(memory_id) for memory_id in memory_ids], **changes}
    return client.put(f"/api/v1/songs/{song_id}", body, content_type="application/json", headers=_bearer(user))


def _row(couple: Couple, memory_id: uuid.UUID) -> tuple[uuid.UUID | None, int]:
    row = MemoryRow.objects.for_couple(CoupleId(couple.id)).get(id=memory_id)
    return row.song_id, row.version


def _changes(couple: Couple) -> list[tuple[str, uuid.UUID, uuid.UUID | None]]:
    index = SyncEntityIndex.objects.filter(couple_id=couple.id).order_by("seq")
    return [(row.entity_type, row.entity_id, row.author_id) for row in index]


def _audit(entity_id: uuid.UUID) -> list[tuple[str, str, dict[str, Any]]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, outcome, changes::text FROM audit_event WHERE entity_id = %s ORDER BY id", [entity_id]
        )
        return [(action, outcome, json.loads(changes)) for action, outcome, changes in cursor.fetchall()]


@pytest.mark.req("REQ-F-SONG-03", "REQ-F-SONG-07")
@pytest.mark.django_db(transaction=True)
def test_create_and_edit_link_memories(client: Client) -> None:
    couple, author, partner = _couple()
    older = make_memory_row(couple, author, memory_date=date(2026, 1, 1))
    newer = make_memory_row(couple, author, memory_date=date(2026, 12, 1))
    later = make_memory_row(couple, author, memory_date=date(2026, 6, 1))
    theirs = make_memory_row(couple, partner, memory_date=date(2026, 3, 1))
    song_id = uuid.uuid7()

    created = _put(client, author, song_id, [older.id, newer.id])

    assert created.status_code == 201, created.json()
    assert created.json()["memory_ids"] == [str(newer.id), str(older.id)]
    assert _changes(couple) == [
        ("song", song_id, author.id),
        ("memory", older.id, author.id),
        ("memory", newer.id, author.id),
    ]

    MemoryRow.objects.for_couple(CoupleId(couple.id)).filter(id=theirs.id).update(song_id=song_id)
    edited = _put(client, author, song_id, [later.id, theirs.id])

    assert (edited.status_code, edited.json()["version"]) == (200, 1)
    assert edited.json()["memory_ids"] == [str(memory.id) for memory in (newer, later, theirs, older)]
    assert _row(couple, later.id) == (song_id, 2)
    assert _row(couple, older.id) == (song_id, 2)
    assert _row(couple, theirs.id) == (song_id, 1)
    assert _changes(couple)[-1] == ("memory", later.id, author.id)
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 4


@pytest.mark.req("DEC-082", "DEC-083")
@pytest.mark.django_db(transaction=True)
def test_a_memory_moves_from_its_old_song_and_a_repeat_writes_nothing(client: Client) -> None:
    couple, author, _ = _couple()
    old, new = make_song_row(couple, author), make_song_row(couple, author)
    moved = make_memory_row(couple, author, song_id=old.id)
    stored = SongRow.objects.for_couple(CoupleId(couple.id)).values("version", "updated_at")
    before = [stored.get(id=song.id) for song in (old, new)]

    for _ in range(2):
        response = _put(client, author, new.id, [moved.id])
        assert (response.status_code, response.json()["memory_ids"]) == (200, [str(moved.id)])

    assert _row(couple, moved.id) == (new.id, 2)
    assert [stored.get(id=song.id) for song in (old, new)] == before
    assert _changes(couple) == [("memory", moved.id, author.id)]
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
    assert _audit(new.id) == []
    [(action, outcome, changes)] = _audit(moved.id)
    assert (action, outcome) == ("memory.updated", "success")
    assert changes == {"song_id": {"from": str(old.id), "to": str(new.id)}, "version": {"from": 1, "to": 2}}


@pytest.mark.req("REQ-F-SONG-06", "DEC-084")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["partner", "unknown", "deleted", "another_couple"])
def test_a_refused_memory_leaves_everything_as_it_was(client: Client, kind: str) -> None:
    couple, author, partner = _couple()
    other, stranger, _ = _couple()
    song = make_song_row(couple, author)
    mine = make_memory_row(couple, author)
    makers: dict[str, Callable[[], uuid.UUID]] = {
        "partner": lambda: make_memory_row(couple, partner).id,
        "unknown": uuid.uuid7,
        "deleted": lambda: make_memory_row(couple, author, deleted_at=CREATED_AT).id,
        "another_couple": lambda: make_memory_row(other, stranger).id,
    }
    bad = makers[kind]()
    stored = SongRow.objects.for_couple(CoupleId(couple.id)).values("title", "version", "updated_at")
    before = stored.get(id=song.id)

    response = _put(client, author, song.id, [mine.id, bad], title="Renamed")

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/memory_ids/1", "code": "invalid_reference"}]
    assert stored.get(id=song.id) == before
    assert _row(couple, mine.id) == (None, 1)
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 0
    assert _changes(couple) == []
    assert [(action, outcome) for action, outcome, _ in _audit(song.id)] == [("song.updated", "rejected")]


@pytest.mark.req("DEC-087")
@pytest.mark.django_db(transaction=True)
def test_too_many_memories_are_a_format_error(client: Client) -> None:
    _, author, _ = _couple()
    song_id = uuid.uuid7()

    response = _put(client, author, song_id, [uuid.uuid7() for _ in range(101)])

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/memory_ids", "code": "too_many_items"}]
    assert _audit(song_id) == []


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_one_link_and_a_hundred_cost_the_same_statements(client: Client) -> None:
    couple, author, _ = _couple()
    client.get("/api/v1/songs", headers=_bearer(author))  # warms the cached actor
    costs = []
    for count in (1, 100):
        song = make_song_row(couple, author)
        ids = [make_memory_row(couple, author).id for _ in range(count)]
        with CaptureQueriesContext(connection) as queries:
            response = _put(client, author, song.id, ids)
        assert (response.status_code, len(response.json()["memory_ids"])) == (200, count)
        costs.append(len(queries))

    assert costs[0] == costs[1]
