"""In-memory memory, place and song ports, with the visibility rule, versioning and ordering of the real ones."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from cherrylove.memories.application.ports import LockedMemory, UnlinkedMemory
from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.ids import CoupleId, UserId


@dataclass(frozen=True)
class LinkedMemory:
    id: uuid.UUID
    couple_id: CoupleId
    author_id: UserId
    place_id: PlaceId | None
    memory_date: date = date(2026, 10, 31)
    version: int = 1
    deleted_at: datetime | None = None
    song_id: SongId | None = None


def _gallery_order(memories: list[LinkedMemory]) -> list[uuid.UUID]:
    return [memory.id for memory in sorted(memories, key=lambda m: (m.memory_date, m.id), reverse=True)]


@dataclass
class InMemoryPlaceRepository:
    rows: dict[PlaceId, Place] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, place_id: PlaceId) -> Place | None:
        place = self.rows.get(place_id)
        if place is None or place.couple_id != couple_id or not place.is_visible_to(user_id):
            return None
        return place

    def add(self, place: Place) -> bool:
        if place.id in self.rows:
            return False
        self.rows[place.id] = place
        return True

    def save(self, place: Place) -> Place:
        saved = replace(place, version=place.version + 1)
        self.rows[place.id] = saved
        return saved


@dataclass
class InMemorySongRepository:
    rows: dict[SongId, Song] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, song_id: SongId) -> Song | None:
        song = self.rows.get(song_id)
        if song is None or song.couple_id != couple_id or not song.is_visible_to(user_id):
            return None
        return song

    def add(self, song: Song) -> bool:
        if song.id in self.rows:
            return False
        self.rows[song.id] = song
        return True

    def save(self, song: Song) -> Song:
        saved = replace(song, version=song.version + 1)
        self.rows[song.id] = saved
        return saved


@dataclass
class InMemoryMemoryLinks:
    rows: dict[uuid.UUID, LinkedMemory] = field(default_factory=dict)
    # The places and songs a memory may link to; `locked` keeps the calls in order.
    places: InMemoryPlaceRepository = field(default_factory=InMemoryPlaceRepository)
    songs: InMemorySongRepository = field(default_factory=InMemorySongRepository)
    locked: list[tuple[str, uuid.UUID]] = field(default_factory=list)

    def lock_live_song(self, couple_id: CoupleId, song_id: SongId) -> bool:
        self.locked.append(("song", song_id.value))
        song = self.songs.rows.get(song_id)
        return song is not None and song.couple_id == couple_id and song.deleted_at is None

    def lock_live_place(self, couple_id: CoupleId, place_id: PlaceId) -> bool:
        self.locked.append(("place", place_id.value))
        place = self.places.rows.get(place_id)
        return place is not None and place.couple_id == couple_id and place.deleted_at is None

    def add(self, memory: LinkedMemory) -> LinkedMemory:
        self.rows[memory.id] = memory
        return memory

    def live(self, couple_id: CoupleId, target: PlaceId | SongId) -> list[LinkedMemory]:
        return [
            memory
            for memory in self.rows.values()
            if memory.couple_id == couple_id
            and target in (memory.place_id, memory.song_id)
            and memory.deleted_at is None
        ]

    def unlink_place(self, couple_id: CoupleId, place_id: PlaceId, *, now: datetime) -> list[UnlinkedMemory]:
        return self._unlink(couple_id, place_id)

    def unlink_song(self, couple_id: CoupleId, song_id: SongId, *, now: datetime) -> list[UnlinkedMemory]:
        return self._unlink(couple_id, song_id)

    def _unlink(self, couple_id: CoupleId, target: PlaceId | SongId) -> list[UnlinkedMemory]:
        found = sorted(self.live(couple_id, target), key=lambda memory: memory.id)
        for memory in found:
            cleared = replace(memory, song_id=None) if isinstance(target, SongId) else replace(memory, place_id=None)
            self.rows[memory.id] = replace(cleared, version=memory.version + 1)
        return [UnlinkedMemory(memory.id, memory.author_id, memory.version) for memory in found]

    def lock_memories(self, couple_id: CoupleId, memory_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LockedMemory]:
        found: dict[uuid.UUID, LockedMemory] = {}
        for memory_id in sorted(set(memory_ids)):
            memory = self.rows.get(memory_id)
            if memory is None or memory.couple_id != couple_id or memory.deleted_at is not None:
                continue
            self.locked.append(("memory", memory_id))
            song_id = None if memory.song_id is None else memory.song_id.value
            found[memory_id] = LockedMemory(memory_id, memory.author_id, memory.version, song_id)
        return found

    def link_song(
        self, couple_id: CoupleId, song_id: SongId, memory_ids: Sequence[uuid.UUID], *, now: datetime
    ) -> None:
        for memory_id in memory_ids:
            memory = self.rows[memory_id]
            self.rows[memory_id] = replace(memory, song_id=song_id, version=memory.version + 1)


@dataclass
class InMemoryPlaceReader:
    """The read side over the same rows as the repository and the links."""

    places: InMemoryPlaceRepository
    memories: InMemoryMemoryLinks

    def get(self, couple_id: CoupleId, place_id: PlaceId) -> Place | None:
        place = self.places.rows.get(place_id)
        return None if place is None or place.couple_id != couple_id else place

    def list_live(self, couple_id: CoupleId, after: PlaceId | None, limit: int) -> list[Place]:
        live = sorted(
            (
                place
                for place in self.places.rows.values()
                if place.couple_id == couple_id
                and place.deleted_at is None
                and (after is None or place.id.value < after.value)
            ),
            key=lambda place: place.id.value,
            reverse=True,
        )
        return live[:limit]

    def memory_counts(self, couple_id: CoupleId, place_ids: Sequence[PlaceId]) -> dict[PlaceId, int]:
        counts = {place_id: len(self.memories.live(couple_id, place_id)) for place_id in place_ids}
        return {place_id: count for place_id, count in counts.items() if count}

    def memory_ids(self, couple_id: CoupleId, place_id: PlaceId) -> list[uuid.UUID]:
        return _gallery_order(self.memories.live(couple_id, place_id))


@dataclass
class InMemorySongReader:
    songs: InMemorySongRepository
    memories: InMemoryMemoryLinks

    def get(self, couple_id: CoupleId, song_id: SongId) -> Song | None:
        song = self.songs.rows.get(song_id)
        return None if song is None or song.couple_id != couple_id else song

    def list_live(self, couple_id: CoupleId, after: SongId | None, limit: int) -> list[Song]:
        live = sorted(
            (
                song
                for song in self.songs.rows.values()
                if song.couple_id == couple_id
                and song.deleted_at is None
                and (after is None or song.id.value < after.value)
            ),
            key=lambda song: song.id.value,
            reverse=True,
        )
        return live[:limit]

    def memory_ids(self, couple_id: CoupleId, song_ids: Sequence[SongId]) -> dict[SongId, list[uuid.UUID]]:
        found = {song_id: _gallery_order(self.memories.live(couple_id, song_id)) for song_id in song_ids}
        return {song_id: ids for song_id, ids in found.items() if ids}


@dataclass
class InMemoryMediaFiles:
    """Records the calls in order; `refusal` is raised by the next attach."""

    calls: list[tuple[str, uuid.UUID]] = field(default_factory=list)
    refusal: Exception | None = None

    def attach_audio(self, actor: Actor, media_id: uuid.UUID) -> None:
        if self.refusal is not None:
            raise self.refusal
        self.calls.append(("attach", media_id))

    def attach_memory(self, actor: Actor, media_id: uuid.UUID, kind: MediaKind) -> None:
        if self.refusal is not None:
            raise self.refusal
        self.calls.append(("attach", media_id))

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        self.calls.append(("detach", media_id))


@dataclass
class InMemoryMemoryRepository:
    rows: dict[MemoryId, Memory] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, memory_id: MemoryId) -> Memory | None:
        memory = self.rows.get(memory_id)
        if memory is None or memory.couple_id != couple_id or not memory.is_visible_to(user_id):
            return None
        return memory

    def add(self, memory: Memory) -> bool:
        if memory.id in self.rows:
            return False
        self.rows[memory.id] = memory
        return True

    def save(self, memory: Memory) -> Memory:
        saved = replace(memory, version=memory.version + 1)
        self.rows[memory.id] = saved
        return saved


@dataclass
class InMemoryMemoryReader:
    memories: InMemoryMemoryRepository

    def get(self, couple_id: CoupleId, memory_id: MemoryId) -> Memory | None:
        memory = self.memories.rows.get(memory_id)
        return None if memory is None or memory.couple_id != couple_id else memory

    def list_live(self, couple_id: CoupleId, after: tuple[date, MemoryId] | None, limit: int) -> list[Memory]:
        live = sorted(
            (
                memory
                for memory in self.memories.rows.values()
                if memory.couple_id == couple_id
                and memory.deleted_at is None
                and (after is None or (memory.memory_date, memory.id.value) < (after[0], after[1].value))
            ),
            key=lambda memory: (memory.memory_date, memory.id.value),
            reverse=True,
        )
        return live[:limit]
