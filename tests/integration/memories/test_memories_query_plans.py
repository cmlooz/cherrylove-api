"""The memories reads and link queries use the DATA-001 indexes (IMPL-API-001 F4.14; ADR-005 §7, DATA-001)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import pytest
from django.db import connection, connections
from pytest_django import DjangoDbBlocker

from cherrylove.memories.domain.memory import MemoryId
from cherrylove.memories.domain.place import PlaceId
from cherrylove.memories.domain.song import SongId
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.memories.infrastructure.queries import DjangoMemoryReader, DjangoPlaceReader, DjangoSongReader
from cherrylove.memories.infrastructure.repositories import MEMORY_PRIMARY_KEY, DjangoMemoryLinks
from cherrylove.shared.application.cipher import FieldLocation
from cherrylove.shared.domain.ids import CoupleId
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user

pytestmark = pytest.mark.integration

NOW = datetime(2050, 1, 1, 12, tzinfo=UTC)
FIRST_DAY = date(2020, 1, 1)
TABLES = "memories_place, memories_song, memories_memory"


@pytest.fixture(scope="module", autouse=True)
def _app_role_may_analyze(django_db_setup: None, django_db_blocker: DjangoDbBlocker) -> Iterator[None]:
    """The app role does not own the tables, so PostgreSQL skips its ANALYZE with only a warning, and the plans
    would come from default estimates. The seed is never committed, so no other role can analyze it."""
    role = connections["default"].settings_dict["USER"]

    def run(statement: str) -> None:
        with django_db_blocker.unblock(), connections["maintenance"].cursor() as cursor:
            cursor.execute(statement)

    run(f"GRANT MAINTAIN ON {TABLES} TO {role}")
    yield
    run(f"REVOKE MAINTAIN ON {TABLES} FROM {role}")


class _NoDecryption:
    """No plan needs a plaintext, and a seeded ciphertext would only decrypt for its own row."""

    def encrypt(self, couple_id: CoupleId, where: FieldLocation, plaintext: str) -> bytes:
        raise NotImplementedError

    def decrypt(self, couple_id: CoupleId, where: FieldLocation, blob: bytes) -> str:
        return ""


@dataclass(frozen=True)
class _Seed:
    couple_id: CoupleId
    # Live ones, oldest first.
    place_ids: list[PlaceId]
    song_ids: list[SongId]


def _seed() -> _Seed:
    couples = []
    for name in ("first", "second"):
        users = (make_user(f"{name}-a@example.com"), make_user(f"{name}-b@example.com"))
        couples.append((make_couple(*users), users))

    places: list[PlaceRow] = []
    songs: list[SongRow] = []
    memories: list[MemoryRow] = []
    seeds = []
    # The other couple owns most places and songs: with half of them each, a walk of the primary key costs the same.
    for (couple, users), place_count in zip(couples, (250, 2500), strict=True):
        common: dict[str, Any] = {"couple_id": couple.id, "created_at": CREATED_AT, "updated_at": CREATED_AT}
        live_places: list[uuid.UUID] = []
        live_songs: list[uuid.UUID] = []
        # Mostly tombstones: the partial live index is then clearly cheaper than the unique (couple_id, id) one.
        for number in range(place_count):
            live = number % 5 == 0
            owner: dict[str, Any] = {**common, "author_id": users[number % 2].id, "deleted_at": None if live else NOW}
            place = PlaceRow(id=uuid.uuid7(), name="Place", latitude=1, longitude=1, **owner)
            track = "track:4uLU6hMCjMI75M1A2tKUQC"
            song = SongRow(id=uuid.uuid7(), title="Song", source_type="spotify", provider_ref=track, **owner)
            places.append(place)
            songs.append(song)
            if live:
                live_places.append(place.id)
                live_songs.append(song.id)
        # Few memories per place and song, so their indexes beat a walk of the couple's gallery.
        for number in range(1000):
            memories.append(
                MemoryRow(
                    id=uuid.uuid7(),
                    author_id=users[number % 2].id,
                    memory_date=FIRST_DAY + timedelta(days=number % 350),
                    media_kind="photo",
                    external_url="https://example.com/photo.jpg",
                    place_id=live_places[number % len(live_places)],
                    song_id=live_songs[number % len(live_songs)],
                    deleted_at=NOW if number % 10 == 9 else None,
                    **common,
                )
            )
        seeds.append(
            _Seed(CoupleId(couple.id), [PlaceId(i) for i in live_places], [SongId(i) for i in live_songs]),
        )
    PlaceRow.unscoped.bulk_create(places)
    SongRow.unscoped.bulk_create(songs)
    MemoryRow.unscoped.bulk_create(memories)
    with connection.cursor() as cursor:
        cursor.execute(f"ANALYZE {TABLES}")
    return seeds[0]


def _gallery(seed: _Seed) -> None:
    reader = DjangoMemoryReader(_NoDecryption())
    reader.list_live(seed.couple_id, None, 21)
    reader.list_live(seed.couple_id, (FIRST_DAY + timedelta(days=175), MemoryId(uuid.uuid7())), 21)


def _places(seed: _Seed) -> None:
    reader = DjangoPlaceReader(_NoDecryption())
    reader.list_live(seed.couple_id, None, 21)
    reader.list_live(seed.couple_id, seed.place_ids[25], 21)


def _songs(seed: _Seed) -> None:
    reader = DjangoSongReader(_NoDecryption())
    reader.list_live(seed.couple_id, None, 21)
    reader.list_live(seed.couple_id, seed.song_ids[25], 21)


def _place_memories(seed: _Seed) -> None:
    reader = DjangoPlaceReader(_NoDecryption())
    reader.memory_counts(seed.couple_id, seed.place_ids[:10])
    reader.memory_ids(seed.couple_id, seed.place_ids[0])


def _song_memories(seed: _Seed) -> None:
    DjangoSongReader(_NoDecryption()).memory_ids(seed.couple_id, seed.song_ids[:10])


def _unlink_place(seed: _Seed) -> None:
    DjangoMemoryLinks().unlink_place(seed.couple_id, seed.place_ids[0], now=NOW)


def _unlink_song(seed: _Seed) -> None:
    DjangoMemoryLinks().unlink_song(seed.couple_id, seed.song_ids[0], now=NOW)


def _queries(table: str, run: Callable[[], None]) -> list[tuple[str, Any]]:
    """The SQL and params really sent for the table, kept apart so nothing is interpolated."""
    captured: list[tuple[str, Any]] = []

    def record(execute: Callable[..., Any], sql: str, params: Any, many: bool, context: dict[str, Any]) -> Any:
        if f'"{table}"' in sql:
            captured.append((sql, params))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record):
        run()
    return captured


def _explain(sql: str, params: Any) -> dict[str, Any]:
    with connection.cursor() as cursor:
        # The test tables are small, so a sequential scan could win on cost alone.
        cursor.execute("SET LOCAL enable_seqscan = off")
        cursor.execute(f"EXPLAIN (FORMAT JSON) {sql}", params)
        row = cursor.fetchone()
    assert row is not None
    document = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    return cast("dict[str, Any]", document[0]["Plan"])


def _nodes(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


GALLERY = "memories_memory_gallery_idx"
BY_PLACE = "memories_memory_cpl_place_idx"
BY_SONG = "memories_memory_cpl_song_idx"
LIVE_PLACES = "memories_place_couple_live_idx"
LIVE_SONGS = "memories_song_couple_live_idx"


@pytest.mark.req("REQ-N-PERF-03")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("run", "table", "indexes"),
    [
        (_gallery, "memories_memory", [GALLERY, GALLERY]),
        (_places, "memories_place", [LIVE_PLACES, LIVE_PLACES]),
        (_songs, "memories_song", [LIVE_SONGS, LIVE_SONGS]),
        (_place_memories, "memories_memory", [BY_PLACE, BY_PLACE]),
        (_song_memories, "memories_memory", [BY_SONG]),
        # The unlink finds the memories by their link, then updates them by primary key.
        (_unlink_place, "memories_memory", [BY_PLACE, MEMORY_PRIMARY_KEY]),
        (_unlink_song, "memories_memory", [BY_SONG, MEMORY_PRIMARY_KEY]),
    ],
    ids=["gallery", "places", "songs", "place-memories", "song-memories", "unlink-place", "unlink-song"],
)
def test_a_memories_query_uses_its_index(run: Callable[[_Seed], None], table: str, indexes: list[str]) -> None:
    seed = _seed()

    queries = _queries(table, lambda: run(seed))

    assert len(queries) == len(indexes)
    for (sql, params), index in zip(queries, indexes, strict=True):
        nodes = list(_nodes(_explain(sql, params)))
        assert index in {node.get("Index Name") for node in nodes}, sql
        assert not [n for n in nodes if n["Node Type"] == "Seq Scan" and n.get("Relation Name") == table], sql
