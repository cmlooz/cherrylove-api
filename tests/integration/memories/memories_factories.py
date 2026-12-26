"""Row-level builders for memories table tests."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory, Place, Song
from tests.integration.cards.factories import CREATED_AT


def make_place_row(
    couple: Couple,
    author: User,
    *,
    name: str = "Parque del Perro",
    latitude: Decimal = Decimal("3.437200"),
    longitude: Decimal = Decimal("-76.541300"),
    description_enc: bytes | None = None,
    deleted_at: datetime | None = None,
) -> Place:
    row = Place(
        couple_id=couple.id,
        author_id=author.id,
        name=name,
        latitude=latitude,
        longitude=longitude,
        description_enc=description_enc,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
        deleted_at=deleted_at,
    )
    row.save(force_insert=True)
    return row


def make_song_row(
    couple: Couple,
    author: User,
    *,
    title: str = "Our song",
    source_type: str = "spotify",
    media_id: uuid.UUID | None = None,
    url: str | None = None,
    provider_ref: str | None = "track:4uLU6hMCjMI75M1A2tKUQC",
    note_enc: bytes | None = None,
    deleted_at: datetime | None = None,
) -> Song:
    row = Song(
        couple_id=couple.id,
        author_id=author.id,
        title=title,
        source_type=source_type,
        media_id=media_id,
        url=url,
        provider_ref=provider_ref,
        note_enc=note_enc,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
        deleted_at=deleted_at,
    )
    row.save(force_insert=True)
    return row


def make_memory_row(
    couple: Couple,
    author: User,
    *,
    memory_id: uuid.UUID | None = None,
    memory_date: date = date(2026, 10, 31),
    media_kind: str = "photo",
    media_id: uuid.UUID | None = None,
    external_url: str | None = "https://example.com/photo.jpg",
    description_enc: bytes | None = None,
    song_id: uuid.UUID | None = None,
    place_id: uuid.UUID | None = None,
    version: int = 1,
    deleted_at: datetime | None = None,
) -> Memory:
    row = Memory(
        id=memory_id or uuid.uuid7(),
        couple_id=couple.id,
        author_id=author.id,
        memory_date=memory_date,
        media_kind=media_kind,
        media_id=media_id,
        external_url=external_url,
        description_enc=description_enc,
        song_id=song_id,
        place_id=place_id,
        version=version,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
        deleted_at=deleted_at,
    )
    row.save(force_insert=True)
    return row
