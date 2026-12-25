"""The memories tables (F4.9a; DATA-001 §1/§4, DEC-078, DEC-086, REQ-N-ARC-05)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connections, models, transaction

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory
from cherrylove.shared.domain.ids import CoupleId
from tests.integration.cards.factories import make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_place_row, make_song_row

pytestmark = pytest.mark.integration
DBS = ["default", "maintenance"]
MEDIA_ID = uuid.UUID("01890000-0000-7000-8000-000000000001")
HTTPS = "https://example.com/song.mp3"


def _member() -> tuple[Couple, User]:
    """The email is unique because transaction tests leave their rows behind."""
    user = make_user(f"m.{uuid.uuid4().hex}@example.com")
    return make_couple(user), user


def _reload(memory: Memory) -> Memory:
    return Memory.objects.for_couple(CoupleId(memory.couple_id)).get(id=memory.id)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("source", "constraint"),
    [
        ({"source_type": "upload", "provider_ref": None}, "memories_song_upload_source"),
        ({"source_type": "audio_url", "provider_ref": None}, "memories_song_audio_url_source"),
        ({"source_type": "spotify", "provider_ref": None}, "memories_song_spotify_source"),
        ({"source_type": "youtube", "provider_ref": None}, "memories_song_youtube_source"),
        (
            {"source_type": "upload", "provider_ref": None, "media_id": MEDIA_ID, "url": HTTPS},
            "memories_song_upload_source",
        ),
        ({"source_type": "audio_url", "url": HTTPS}, "memories_song_audio_url_source"),
        ({"source_type": "spotify", "media_id": MEDIA_ID}, "memories_song_spotify_source"),
        ({"source_type": "youtube", "url": HTTPS}, "memories_song_youtube_source"),
        ({"source_type": "vinyl"}, "memories_song_source_type"),
        (
            {"source_type": "audio_url", "provider_ref": None, "url": "http://example.com/song.mp3"},
            "memories_song_url_https",
        ),
    ],
    ids=[
        "upload-without-media",
        "audio_url-without-url",
        "spotify-without-ref",
        "youtube-without-ref",
        "upload-with-url",
        "audio_url-with-ref",
        "spotify-with-media",
        "youtube-with-url",
        "unknown-type",
        "http-url",
    ],
)
def test_an_illegal_song_source_is_refused(source: dict[str, Any], constraint: str) -> None:
    couple, author = _member()
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        make_song_row(couple, author, **source)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(
    "source",
    [
        {"source_type": "upload", "provider_ref": None, "media_id": MEDIA_ID},
        {"source_type": "audio_url", "provider_ref": None, "url": HTTPS},
        {"source_type": "spotify"},
        {"source_type": "youtube", "provider_ref": "dQw4w9WgXcQ"},
    ],
    ids=["upload", "audio_url", "spotify", "youtube"],
)
def test_a_legal_song_source_is_accepted(source: dict[str, Any]) -> None:
    couple, author = _member()
    make_song_row(couple, author, **source)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"media_id": MEDIA_ID}, "memories_memory_one_source"),
        ({"external_url": None}, "memories_memory_one_source"),
        ({"media_kind": "audio"}, "memories_memory_media_kind"),
        ({"external_url": "http://example.com/photo.jpg"}, "memories_memory_url_https"),
    ],
    ids=["two-sources", "no-source", "unknown-kind", "http-url"],
)
def test_an_illegal_memory_is_refused(columns: dict[str, Any], constraint: str) -> None:
    couple, author = _member()
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        make_memory_row(couple, author, **columns)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
def test_a_memory_cannot_link_to_another_couple() -> None:
    couple, author = _member()
    other_couple, other_author = _member()
    song = make_song_row(other_couple, other_author)
    place = make_place_row(other_couple, other_author)
    with pytest.raises(IntegrityError, match="memories_memory_song_fk"), transaction.atomic():
        make_memory_row(couple, author, song_id=song.id)
    with pytest.raises(IntegrityError, match="memories_memory_place_fk"), transaction.atomic():
        make_memory_row(couple, author, place_id=place.id)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("build", "constraint"),
    [
        (make_place_row, "memories_place_author_membership_fk"),
        (make_song_row, "memories_song_author_membership_fk"),
        (make_memory_row, "memories_memory_author_membership_fk"),
    ],
    ids=["place", "song", "memory"],
)
def test_the_author_must_be_a_member_of_the_couple(
    build: Callable[[Couple, User], models.Model], constraint: str
) -> None:
    couple, _ = _member()
    _, outsider = _member()
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        build(couple, outsider)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("latitude", "longitude", "constraint"),
    [
        ("90.000001", "0", "memories_place_latitude_range"),
        ("-90.000001", "0", "memories_place_latitude_range"),
        ("0", "180.000001", "memories_place_longitude_range"),
        ("0", "-180.000001", "memories_place_longitude_range"),
    ],
)
def test_coordinates_out_of_range_are_refused(latitude: str, longitude: str, constraint: str) -> None:
    couple, author = _member()
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        make_place_row(couple, author, latitude=Decimal(latitude), longitude=Decimal(longitude))


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
@pytest.mark.parametrize(("latitude", "longitude"), [("90", "180"), ("-90", "-180")])
def test_the_coordinate_limits_are_accepted(latitude: str, longitude: str) -> None:
    couple, author = _member()
    make_place_row(couple, author, latitude=Decimal(latitude), longitude=Decimal(longitude))


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
def test_a_hard_delete_of_a_place_clears_only_the_place_link() -> None:
    couple, author = _member()
    song = make_song_row(couple, author)
    place = make_place_row(couple, author)
    memory = make_memory_row(couple, author, song_id=song.id, place_id=place.id)
    place.delete()
    stored = _reload(memory)
    assert stored.place_id is None
    assert (stored.couple_id, stored.author_id, stored.song_id) == (couple.id, author.id, song.id)


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db
def test_a_hard_delete_of_a_song_clears_only_the_song_link() -> None:
    couple, author = _member()
    song = make_song_row(couple, author)
    place = make_place_row(couple, author)
    memory = make_memory_row(couple, author, song_id=song.id, place_id=place.id)
    song.delete()
    stored = _reload(memory)
    assert stored.song_id is None
    assert (stored.couple_id, stored.author_id, stored.place_id) == (couple.id, author.id, place.id)


def _memories_tables() -> set[str]:
    with connections["maintenance"].cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE tablename LIKE 'memories\\_%'")
        return {row[0] for row in cursor.fetchall()}


@pytest.mark.req("REQ-N-ARC-05")
@pytest.mark.django_db(databases=DBS, transaction=True)
def test_the_migrations_go_back_to_zero_and_forward_again() -> None:
    try:
        call_command("migrate", "memories", "zero", database="maintenance", verbosity=0)
        assert _memories_tables() == set()
    finally:
        # Later tests need the tables even when this one fails.
        call_command("migrate", "memories", database="maintenance", verbosity=0)
    assert _memories_tables() == {"memories_memory", "memories_place", "memories_song"}
    couple, author = _member()
    song = make_song_row(couple, author)
    place = make_place_row(couple, author)
    memory = make_memory_row(couple, author, song_id=song.id, place_id=place.id)
    assert _reload(memory).song_id == song.id
