"""PostgreSQL adapters of the MemoryRepository, PlaceRepository, SongRepository and MemoryLinks ports."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, cast

from django.db.models import F, Q, QuerySet

from cherrylove.memories.application.ports import LockedMemory, UnlinkedMemory
from cherrylove.memories.domain.memory import Memory, MemoryId
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.infrastructure.mappers import (
    memory_to_columns,
    memory_to_domain,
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

MEMORY_PRIMARY_KEY = "memories_memory_pkey"
PLACE_PRIMARY_KEY = "memories_place_pkey"
SONG_PRIMARY_KEY = "memories_song_pkey"


def _visible_to(user_id: UserId) -> Q:
    return Q(author_id=user_id.value) | Q(deleted_at__isnull=True)


class DjangoMemoryRepository:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, memory_id: MemoryId) -> Memory | None:
        rows = MemoryRow.objects.for_couple(couple_id).select_for_update(no_key=True)
        row = rows.filter(_visible_to(user_id), id=memory_id.value).first()
        return None if row is None else memory_to_domain(row, self._cipher)

    def add(self, memory: Memory) -> bool:
        return insert_unless_taken(self._row(memory), primary_key=MEMORY_PRIMARY_KEY)

    def save(self, memory: Memory) -> Memory:
        saved = replace(memory, version=memory.version + 1)
        self._row(saved).save(force_update=True)
        return saved

    def _row(self, memory: Memory) -> MemoryRow:
        return MemoryRow(**cast("dict[str, Any]", memory_to_columns(memory, self._cipher)))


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


def _lock_live(rows: QuerySet[Any], target: uuid.UUID) -> bool:
    # One query: after waiting for a delete, PostgreSQL checks `deleted_at` again.
    locked = rows.select_for_update(no_key=True).filter(id=target, deleted_at__isnull=True)
    return locked.values_list("id", flat=True).first() is not None


class DjangoMemoryLinks:
    """Locks, sets and clears the links of memories without reading any encrypted column."""

    def lock_live_song(self, couple_id: CoupleId, song_id: SongId) -> bool:
        return _lock_live(SongRow.objects.for_couple(couple_id), song_id.value)

    def lock_live_place(self, couple_id: CoupleId, place_id: PlaceId) -> bool:
        return _lock_live(PlaceRow.objects.for_couple(couple_id), place_id.value)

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

    def lock_memories(self, couple_id: CoupleId, memory_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LockedMemory]:
        if not memory_ids:
            return {}
        rows = MemoryRow.objects.for_couple(couple_id).select_for_update(no_key=True)
        locked = rows.filter(deleted_at__isnull=True, id__in=memory_ids).order_by("id")
        return {
            memory_id: LockedMemory(memory_id, UserId(author_id), version, song_id)
            for memory_id, author_id, version, song_id in locked.values_list("id", "author_id", "version", "song_id")
        }

    def link_song(
        self, couple_id: CoupleId, song_id: SongId, memory_ids: Sequence[uuid.UUID], *, now: datetime
    ) -> None:
        rows = MemoryRow.objects.for_couple(couple_id).filter(id__in=memory_ids)
        rows.update(song_id=song_id.value, version=F("version") + 1, updated_at=now)
