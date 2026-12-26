"""Memories ports. Every method is couple-scoped (ADR-005 §3)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.ids import CoupleId, UserId


class PlaceRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId, user_id: UserId, place_id: PlaceId) -> Place | None:
        """Lock and return the place if `user_id` may see it: live, or their own in any state."""
        ...

    def add(self, place: Place) -> bool:
        """Insert the place; False, with nothing written, when its ID is already taken."""
        ...

    def save(self, place: Place) -> Place:
        """Write the place with version + 1 and return it so; at most once per transaction."""
        ...


class SongRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId, user_id: UserId, song_id: SongId) -> Song | None:
        """Lock and return the song if `user_id` may see it: live, or their own in any state."""
        ...

    def add(self, song: Song) -> bool:
        """Insert the song; False, with nothing written, when its ID is already taken."""
        ...

    def save(self, song: Song) -> Song:
        """Write the song with version + 1 and return it so; at most once per transaction."""
        ...


class MemoryRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId, user_id: UserId, memory_id: MemoryId) -> Memory | None:
        """Lock and return the memory if `user_id` may see it: live, or their own in any state."""
        ...

    def add(self, memory: Memory) -> bool:
        """Insert the memory; False, with nothing written, when its ID is already taken."""
        ...

    def save(self, memory: Memory) -> Memory:
        """Write the memory with version + 1 and return it so; at most once per transaction."""
        ...


class MediaFiles(Protocol):
    """The files of songs and memories; every call joins the caller's transaction."""

    def attach_audio(self, actor: Actor, media_id: uuid.UUID) -> None:
        """Raises `MediaRejected` or `FieldError` when the file cannot be the audio of a song."""
        ...

    def attach_memory(self, actor: Actor, media_id: uuid.UUID, kind: MediaKind) -> None:
        """Raises `MediaRejected` or `FieldError` when the file cannot be the `kind` of a memory."""
        ...

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        """Delete a file no song or memory uses any more."""
        ...


@dataclass(frozen=True, slots=True)
class UnlinkedMemory:
    memory_id: uuid.UUID
    author_id: UserId
    # The version before the unlink.
    version: int


@dataclass(frozen=True, slots=True)
class LockedMemory:
    memory_id: uuid.UUID
    author_id: UserId
    version: int
    song_id: uuid.UUID | None


class MemoryLinks(Protocol):
    def lock_live_song(self, couple_id: CoupleId, song_id: SongId) -> bool:
        """Lock the song if it is live, so it stays so until the transaction ends."""
        ...

    def lock_live_place(self, couple_id: CoupleId, place_id: PlaceId) -> bool:
        """Like `lock_live_song`, for a place."""
        ...

    def unlink_place(self, couple_id: CoupleId, place_id: PlaceId, *, now: datetime) -> list[UnlinkedMemory]:
        """Lock the live memories of the place, clear their link with version + 1 and return them by ID."""
        ...

    def unlink_song(self, couple_id: CoupleId, song_id: SongId, *, now: datetime) -> list[UnlinkedMemory]:
        """Like `unlink_place`, for the memories of a song."""
        ...

    def lock_memories(self, couple_id: CoupleId, memory_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LockedMemory]:
        """Lock, by ID, the live memories of the couple among `memory_ids`; the others are absent."""
        ...

    def link_song(
        self, couple_id: CoupleId, song_id: SongId, memory_ids: Sequence[uuid.UUID], *, now: datetime
    ) -> None:
        """Link to the song, with version + 1, memories that the caller has locked."""
        ...


class MemoryReader(Protocol):
    """Read side of memories, of both partners."""

    def get(self, couple_id: CoupleId, memory_id: MemoryId) -> Memory | None:
        """The memory in any state: the caller applies the visibility rule."""
        ...

    def list_live(self, couple_id: CoupleId, after: tuple[date, MemoryId] | None, limit: int) -> list[Memory]:
        """Up to `limit` live memories by `(memory_date, id)` descending, starting after `after`."""
        ...


class PlaceReader(Protocol):
    """Read side (CQRS-lite). Memory counts and IDs include the live memories of both partners."""

    def get(self, couple_id: CoupleId, place_id: PlaceId) -> Place | None:
        """The place in any state: the caller applies the visibility rule."""
        ...

    def list_live(self, couple_id: CoupleId, after: PlaceId | None, limit: int) -> list[Place]:
        """Up to `limit` live places by `id` descending, starting after `after`."""
        ...

    def memory_counts(self, couple_id: CoupleId, place_ids: Sequence[PlaceId]) -> dict[PlaceId, int]:
        """Places without memories are absent."""
        ...

    def memory_ids(self, couple_id: CoupleId, place_id: PlaceId) -> list[uuid.UUID]:
        """In gallery order: `(memory_date, id)` descending."""
        ...


class SongReader(Protocol):
    """Read side of songs. Memory IDs include the live memories of both partners."""

    def get(self, couple_id: CoupleId, song_id: SongId) -> Song | None:
        """The song in any state: the caller applies the visibility rule."""
        ...

    def list_live(self, couple_id: CoupleId, after: SongId | None, limit: int) -> list[Song]:
        """Up to `limit` live songs by `id` descending, starting after `after`."""
        ...

    def memory_ids(self, couple_id: CoupleId, song_ids: Sequence[SongId]) -> dict[SongId, list[uuid.UUID]]:
        """In gallery order: `(memory_date, id)` descending; songs without memories are absent."""
        ...
