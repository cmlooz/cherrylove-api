"""PostgreSQL adapters of the PlaceRepository, SongRepository and MemoryLinks ports."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Any, cast

from django.db.models import F, Q

from cherrylove.memories.application.ports import UnlinkedMemory
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.infrastructure.mappers import (
    place_to_columns,
    place_to_domain,
    song_to_columns,
    song_to_domain,
)
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.application.cipher import Cipher
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.inserts import insert_unless_taken

PLACE_PRIMARY_KEY = "memories_place_pkey"
SONG_PRIMARY_KEY = "memories_song_pkey"


def _visible_to(user_id: UserId) -> Q:
    return Q(author_id=user_id.value) | Q(deleted_at__isnull=True)


class DjangoPlaceRepository:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, place_id: PlaceId) -> Place | None:
        rows = PlaceRow.objects.for_couple(couple_id).select_for_update(no_key=True)
        row = rows.filter(_visible_to(user_id), id=place_id.value).first()
        return None if row is None else place_to_domain(row, self._cipher)

    def add(self, place: Place) -> bool:
        return insert_unless_taken(
            self._row(place), primary_key=PLACE_PRIMARY_KEY, couple_key="memories_place_couple_id_key"
        )

    def save(self, place: Place) -> Place:
        saved = replace(place, version=place.version + 1)
        self._row(saved).save(force_update=True)
        return saved

    def _row(self, place: Place) -> PlaceRow:
        return PlaceRow(**cast("dict[str, Any]", place_to_columns(place, self._cipher)))


class DjangoSongRepository:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, song_id: SongId) -> Song | None:
        rows = SongRow.objects.for_couple(couple_id).select_for_update(no_key=True)
        row = rows.filter(_visible_to(user_id), id=song_id.value).first()
        return None if row is None else song_to_domain(row, self._cipher)

    def add(self, song: Song) -> bool:
        return insert_unless_taken(
            self._row(song), primary_key=SONG_PRIMARY_KEY, couple_key="memories_song_couple_id_key"
        )

    def save(self, song: Song) -> Song:
        saved = replace(song, version=song.version + 1)
        self._row(saved).save(force_update=True)
        return saved

    def _row(self, song: Song) -> SongRow:
        return SongRow(**cast("dict[str, Any]", song_to_columns(song, self._cipher)))


class DjangoMemoryLinks:
    """Clears a link of memories without reading their encrypted column."""

    def unlink_place(self, couple_id: CoupleId, place_id: PlaceId, *, now: datetime) -> list[UnlinkedMemory]:
        return self._unlink(couple_id, "place_id", place_id.value, now=now)

    def unlink_song(self, couple_id: CoupleId, song_id: SongId, *, now: datetime) -> list[UnlinkedMemory]:
        return self._unlink(couple_id, "song_id", song_id.value, now=now)

    def _unlink(self, couple_id: CoupleId, column: str, target: uuid.UUID, *, now: datetime) -> list[UnlinkedMemory]:
        rows = MemoryRow.objects.for_couple(couple_id)
        link: dict[str, Any] = {column: target}
        unlink: dict[str, Any] = {column: None}
        locked = rows.select_for_update(no_key=True).filter(deleted_at__isnull=True, **link).order_by("id")
        found = list(locked.values_list("id", "author_id", "version"))
        if found:
            linked = rows.filter(id__in=[memory_id for memory_id, _, _ in found])
            linked.update(version=F("version") + 1, updated_at=now, **unlink)
        return [UnlinkedMemory(memory_id, UserId(author_id), version) for memory_id, author_id, version in found]
