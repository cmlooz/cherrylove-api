"""Create or replace a song by its client ID (REQ-F-SONG-05/06/08, REQ-F-SYNC-03/05; ADR-006 §1, ADR-007 §6).

`memory_ids` links memories to the song and never unlinks one (REQ-F-SONG-03/07; DEC-073, 082, 083, 084, 087).
Lock order: song, memories by ID, file, sync; no other song and no place, so it cannot deadlock with the other
writes. A write that changes nothing has no effect, so retries are safe (DEC-059).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from cherrylove.memories.application.audit import FILE_REJECTIONS, LINK_FIELD_CODES, memory_linked, song_change
from cherrylove.memories.application.ports import (
    LockedMemory,
    MediaFiles,
    MemoryLinks,
    SongReader,
    SongRepository,
)
from cherrylove.memories.application.queries.songs import SongDetail
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangedEntity, ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import FieldError, NotFound

MAX_LINKED_MEMORIES = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class UpsertSongCommand:
    actor: Actor
    song_id: uuid.UUID
    title: str
    source: SongSource
    note: str | None = None
    memory_ids: Sequence[uuid.UUID] = ()
    # Accepted and unused: the `base_version` hint arrives in F7.3.
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class UpsertedSong:
    detail: SongDetail
    created: bool


@dataclass(frozen=True, slots=True)
class UpsertSong:
    uow: UnitOfWork
    clock: Clock
    songs: SongRepository
    reader: SongReader
    links: MemoryLinks
    media: MediaFiles
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, command: UpsertSongCommand) -> UpsertedSong:
        actor = command.actor
        song_id = SongId.parse(command.song_id, self.clock, pointer="/song_id")
        # Outside the rejections: too many is a format error, which is never audited.
        positions = _first_positions(command.memory_ids)
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="song",
            entity_id=song_id.value,
            action="song.created",
            errors=FILE_REJECTIONS,
            field_codes=LINK_FIELD_CODES,
        )
        with rejections as attempt, self.uow.atomic():
            locked = self.songs.get_for_update(actor.couple_id, actor.user_id, song_id)
            song = self._add(command, song_id) if locked is None else None
            if song is None:
                locked = locked or self.songs.get_for_update(actor.couple_id, actor.user_id, song_id)
                if locked is None:
                    raise NotFound
                attempt.action = "song.updated"
                # The entity judges first, so a refused writer learns nothing about the memories or the file.
                song = locked.edit(
                    actor.user_id,
                    title=command.title,
                    source=command.source,
                    note=command.note,
                    now=self.clock.now(),
                )
            to_link = self._to_link(actor, song_id, positions)
            song = self._write(actor, locked, song, to_link)
            memory_ids = self.reader.memory_ids(actor.couple_id, [song_id]).get(song_id, [])
            return UpsertedSong(SongDetail(song, memory_ids), created=locked is None)

    def _add(self, command: UpsertSongCommand, song_id: SongId) -> Song | None:
        """None when the ID is already taken."""
        actor = command.actor
        song = Song.create(
            id=song_id,
            couple_id=actor.couple_id,
            author_id=actor.user_id,
            title=command.title,
            source=command.source,
            note=command.note,
            now=self.clock.now(),
        )
        # The row first: a taken ID must not lock a memory or attach the file.
        return song if self.songs.add(song) else None

    def _to_link(self, actor: Actor, song_id: SongId, positions: dict[uuid.UUID, int]) -> list[LockedMemory]:
        """Lock the named memories and judge all of them before any link is written."""
        found = self.links.lock_memories(actor.couple_id, list(positions))
        to_link: list[LockedMemory] = []
        for memory_id, index in positions.items():
            memory = found.get(memory_id)
            # Already linked here is done, whoever wrote the memory.
            if memory is not None and memory.song_id == song_id.value:
                continue
            if memory is None or memory.author_id != actor.user_id:
                raise FieldError(f"/memory_ids/{index}", "invalid_reference")
            to_link.append(memory)
        return to_link

    def _write(self, actor: Actor, before: Song | None, after: Song, to_link: list[LockedMemory]) -> Song:
        """`before` is None for a song just inserted."""
        changed = before != after
        old = None if before is None else before.source.media_id
        new = after.source.media_id
        # The new file before the old one goes: a refusal keeps the song as it was.
        if new is not None and new != old:
            self.media.attach_audio(actor, new)
        saved = after if before is None or not changed else self.songs.save(after)
        if to_link:
            memory_ids = [memory.memory_id for memory in to_link]
            self.links.link_song(actor.couple_id, saved.id, memory_ids, now=self.clock.now())
        events = [memory_linked(actor, memory, saved.id.value) for memory in to_link]
        if changed:
            action = "song.created" if before is None else "song.updated"
            events.insert(0, song_change(action, actor, before, saved))
        self.audit.record_many(events)
        if old is not None and old != new:
            self.media.detach(actor, old)
        if changed:
            self.changes.record(saved.couple_id, "song", saved.id.value, saved.author_id)
        # The song goes first: a device pulling in order knows it before its memories.
        memories = [ChangedEntity(memory.memory_id, memory.author_id) for memory in to_link]
        self.changes.record_many(actor.couple_id, "memory", memories)
        return saved


def _first_positions(memory_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Each different ID with the index where it was first sent."""
    positions: dict[uuid.UUID, int] = {}
    for index, memory_id in enumerate(memory_ids):
        positions.setdefault(memory_id, index)
    if len(positions) > MAX_LINKED_MEMORIES:
        raise FieldError("/memory_ids", "too_many_items")
    return positions
