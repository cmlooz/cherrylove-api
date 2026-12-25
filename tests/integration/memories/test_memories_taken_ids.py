"""A taken place or song ID is seen as taken whatever unique index PostgreSQL checks first (ADR-001 §3)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from django.db import connection

from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.memories.infrastructure.repositories import DjangoPlaceRepository, DjangoSongRepository
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.integration.cards.factories import CREATED_AT, card_cipher, make_couple, make_user

pytestmark = pytest.mark.integration


def _couple_key_first(table: str) -> None:
    """Hide the table behind an empty copy, gone with the transaction, whose couple key is the oldest index.

    PostgreSQL checks unique indexes from the oldest to the newest. The migrations create the primary key first,
    but a restored dump creates the constraints by name, and there `couple_id_key` goes before `pkey`.
    """
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE TEMP TABLE {table} (LIKE {table}) ON COMMIT DROP")
        cursor.execute(f"ALTER TABLE {table} ADD CONSTRAINT {table}_couple_id_key UNIQUE (couple_id, id)")
        cursor.execute(f"ALTER TABLE {table} ADD CONSTRAINT {table}_pkey PRIMARY KEY (id)")


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db
def test_a_taken_place_id_after_a_restore() -> None:
    author = make_user("a@example.com")
    place = Place.create(
        id=PlaceId(uuid.uuid7()),
        couple_id=CoupleId(make_couple(author).id),
        author_id=UserId(author.id),
        name="Our bench",
        latitude=Decimal("3.4372"),
        longitude=Decimal("-76.5413"),
        description=None,
        now=CREATED_AT,
    )
    _couple_key_first("memories_place")
    places = DjangoPlaceRepository(card_cipher())

    assert places.add(place) is True
    assert places.add(place) is False


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db
def test_a_taken_song_id_after_a_restore() -> None:
    author = make_user("a@example.com")
    song = Song.create(
        id=SongId(uuid.uuid7()),
        couple_id=CoupleId(make_couple(author).id),
        author_id=UserId(author.id),
        title="Our song",
        source=SongSource.spotify("track:4uLU6hMCjMI75M1A2tKUQC"),
        note=None,
        now=CREATED_AT,
    )
    _couple_key_first("memories_song")
    songs = DjangoSongRepository(card_cipher())

    assert songs.add(song) is True
    assert songs.add(song) is False
