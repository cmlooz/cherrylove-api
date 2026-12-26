"""Create or replace a memory by its client ID, with its song and place links (REQ-F-MEM-07/08/10,
REQ-F-SONG-07, REQ-F-SYNC-10; ADR-006 §1, ADR-007 §6).

Lock order: song, place, memory, file, sync; the deletes of a song or a place take the same order, so they
cannot deadlock with this. A write that changes nothing has no effect, so retries are safe (DEC-059).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from cherrylove.memories.application.audit import FILE_REJECTIONS, LINK_FIELD_CODES, memory_change
from cherrylove.memories.application.ports import MediaFiles, MemoryLinks, MemoryRepository
from cherrylove.memories.domain.memory import Memory, MemoryId, MemoryMedia
from cherrylove.memories.domain.place import PlaceId
from cherrylove.memories.domain.song import SongId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import FieldError, NotFound


@dataclass(frozen=True, slots=True, kw_only=True)
class UpsertMemoryCommand:
    actor: Actor
    memory_id: uuid.UUID
    memory_date: date
    media: MemoryMedia
    description: str | None = None
    song_id: uuid.UUID | None = None
    place_id: uuid.UUID | None = None
    # Accepted and unused: the `base_version` hint arrives in F7.3.
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class UpsertedMemory:
    memory: Memory
    created: bool


@dataclass(frozen=True, slots=True)
class _Links:
    """The requested links that are live, and the refusal of the first that is not."""

    song_id: SongId | None
    place_id: PlaceId | None
    refusal: FieldError | None


@dataclass(frozen=True, slots=True)
class UpsertMemory:
    uow: UnitOfWork
    clock: Clock
    memories: MemoryRepository
    links: MemoryLinks
    media: MediaFiles
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, command: UpsertMemoryCommand) -> UpsertedMemory:
        actor = command.actor
        memory_id = MemoryId.parse(command.memory_id, self.clock, pointer="/memory_id")
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="memory",
            entity_id=memory_id.value,
            action="memory.created",
            errors=FILE_REJECTIONS,
            field_codes=LINK_FIELD_CODES,
        )
        with rejections as attempt, self.uow.atomic():
            # Always, changed or not: taken after the memory, these locks would deadlock with a delete.
            links = self._lock_links(command)
            locked = self.memories.get_for_update(actor.couple_id, actor.user_id, memory_id)
            if locked is None:
                created = self._create(command, memory_id, links)
                if created is not None:
                    return UpsertedMemory(created, created=True)
                locked = self.memories.get_for_update(actor.couple_id, actor.user_id, memory_id)
                if locked is None:
                    raise NotFound
            attempt.action = "memory.updated"
            return UpsertedMemory(self._edit(command, locked, links), created=False)

    def _lock_links(self, command: UpsertMemoryCommand) -> _Links:
        couple_id = command.actor.couple_id
        song_id: SongId | None = None
        place_id: PlaceId | None = None
        refusal: FieldError | None = None
        if command.song_id is not None:
            if self.links.lock_live_song(couple_id, SongId(command.song_id)):
                song_id = SongId(command.song_id)
            else:
                refusal = FieldError("/song_id", "invalid_reference")
        if command.place_id is not None:
            if self.links.lock_live_place(couple_id, PlaceId(command.place_id)):
                place_id = PlaceId(command.place_id)
            else:
                refusal = refusal or FieldError("/place_id", "invalid_reference")
        return _Links(song_id, place_id, refusal)

    def _create(self, command: UpsertMemoryCommand, memory_id: MemoryId, links: _Links) -> Memory | None:
        """None when the ID is already taken."""
        actor = command.actor
        memory = Memory.create(
            id=memory_id,
            couple_id=actor.couple_id,
            author_id=actor.user_id,
            memory_date=command.memory_date,
            media=command.media,
            description=command.description,
            song_id=links.song_id,
            place_id=links.place_id,
            now=self.clock.now(),
        )
        # The row first: a taken ID is unknown, whatever the links, and must not touch the file.
        if not self.memories.add(memory):
            return None
        if links.refusal is not None:
            raise links.refusal
        if memory.media.media_id is not None:
            self.media.attach_memory(actor, memory.media.media_id, memory.media.kind)
        self.audit.record(memory_change("memory.created", actor, None, memory))
        self.changes.record(memory.couple_id, "memory", memory.id.value, memory.author_id)
        return memory

    def _edit(self, command: UpsertMemoryCommand, locked: Memory, links: _Links) -> Memory:
        actor = command.actor
        # The entity judges first, so a refused writer learns nothing about the links or the file.
        edited = locked.edit(
            actor.user_id,
            memory_date=command.memory_date,
            media=command.media,
            description=command.description,
            song_id=links.song_id,
            place_id=links.place_id,
            now=self.clock.now(),
        )
        # Before the comparison: a refused link was read as None and could look like no change.
        if links.refusal is not None:
            raise links.refusal
        old, new = locked.media, edited.media
        # The file was checked against its kind when attached, and is not attached again.
        if new.media_id is not None and new.media_id == old.media_id and new.kind != old.kind:
            raise FieldError("/media_id", "invalid_media")
        if edited == locked:
            return locked
        # The new file before the old one goes: a refusal keeps the memory as it was.
        if new.media_id is not None and new.media_id != old.media_id:
            self.media.attach_memory(actor, new.media_id, new.kind)
        saved = self.memories.save(edited)
        self.audit.record(memory_change("memory.updated", actor, locked, saved))
        if old.media_id is not None and old.media_id != new.media_id:
            self.media.detach(actor, old.media_id)
        self.changes.record(saved.couple_id, "memory", saved.id.value, saved.author_id)
        return saved
