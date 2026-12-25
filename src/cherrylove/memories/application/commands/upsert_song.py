"""Create or replace a song by its client ID (REQ-F-SONG-05/06/08, REQ-F-SYNC-03/05; ADR-006 §1, ADR-007 §6).

A write that changes nothing has no effect, so retries are safe (DEC-059).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from cherrylove.memories.application.audit import SONG_FIELD_CODES, SONG_REJECTIONS, song_change
from cherrylove.memories.application.ports import MediaFiles, SongReader, SongRepository
from cherrylove.memories.application.queries.songs import SongDetail
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True, kw_only=True)
class UpsertSongCommand:
    actor: Actor
    song_id: uuid.UUID
    title: str
    source: SongSource
    note: str | None = None
    # Both accepted and unused: `memory_ids` arrives in F4.12, the `base_version` hint in F7.3.
    memory_ids: Sequence[uuid.UUID] = ()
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
    media: MediaFiles
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, command: UpsertSongCommand) -> UpsertedSong:
        actor = command.actor
        song_id = SongId.parse(command.song_id, self.clock, pointer="/song_id")
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="song",
            entity_id=song_id.value,
            action="song.created",
            errors=SONG_REJECTIONS,
            field_codes=SONG_FIELD_CODES,
        )
        with rejections as attempt, self.uow.atomic():
            locked = self.songs.get_for_update(actor.couple_id, actor.user_id, song_id)
            if locked is None:
                created = self._create(command, song_id)
                if created is not None:
                    return UpsertedSong(SongDetail(created, []), created=True)
                locked = self.songs.get_for_update(actor.couple_id, actor.user_id, song_id)
                if locked is None:
                    raise NotFound
            attempt.action = "song.updated"
            song = self._edit(command, locked)
            memory_ids = self.reader.memory_ids(actor.couple_id, [song_id]).get(song_id, [])
            return UpsertedSong(SongDetail(song, memory_ids), created=False)

    def _create(self, command: UpsertSongCommand, song_id: SongId) -> Song | None:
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
        # The row first: a taken ID must not attach the file.
        if not self.songs.add(song):
            return None
        if song.source.media_id is not None:
            self.media.attach_audio(actor, song.source.media_id)
        self.audit.record(song_change("song.created", actor, None, song))
        self.changes.record(song.couple_id, "song", song.id.value, song.author_id)
        return song

    def _edit(self, command: UpsertSongCommand, locked: Song) -> Song:
        actor = command.actor
        # The entity judges first, so a refused writer learns nothing about the file.
        edited = locked.edit(
            actor.user_id, title=command.title, source=command.source, note=command.note, now=self.clock.now()
        )
        if edited == locked:
            return locked
        old, new = locked.source.media_id, edited.source.media_id
        # The new file before the old one goes: a refusal keeps the song as it was.
        if new is not None and new != old:
            self.media.attach_audio(actor, new)
        saved = self.songs.save(edited)
        self.audit.record(song_change("song.updated", actor, locked, edited))
        if old is not None and old != new:
            self.media.detach(actor, old)
        self.changes.record(saved.couple_id, "song", saved.id.value, saved.author_id)
        return saved
