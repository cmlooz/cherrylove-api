"""Delete own song, unlink its memories and drop its audio (REQ-F-SONG-08, REQ-F-SYNC-05, ADR-007 §6): a
tombstone; repeating it has no effect (DEC-057).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.memories.application.audit import SONG_REJECTIONS, memory_unlinked, song_change
from cherrylove.memories.application.ports import MediaFiles, MemoryLinks, SongRepository
from cherrylove.memories.domain.song import SongId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangedEntity, ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class DeleteSong:
    uow: UnitOfWork
    clock: Clock
    songs: SongRepository
    links: MemoryLinks
    media: MediaFiles
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, actor: Actor, song_id: uuid.UUID) -> None:
        rejections = recording_rejections(
            self.audit, actor, entity_type="song", entity_id=song_id, action="song.deleted", errors=SONG_REJECTIONS
        )
        with rejections, self.uow.atomic():
            # Not parsed: the contract has no 400 here, and an ID that is not a UUIDv7 finds no song.
            locked = self.songs.get_for_update(actor.couple_id, actor.user_id, SongId(song_id))
            if locked is None:
                raise NotFound
            now = self.clock.now()
            deleted = locked.delete(actor.user_id, now=now)
            if deleted == locked:
                return
            saved = self.songs.save(deleted)
            unlinked = self.links.unlink_song(actor.couple_id, saved.id, now=now)
            events = [memory_unlinked(actor, memory, "song_id", saved.id.value) for memory in unlinked]
            self.audit.record_many([*events, song_change("song.deleted", actor, locked, saved)])
            if locked.source.media_id is not None:
                self.media.detach(actor, locked.source.media_id)
            memories = [ChangedEntity(memory.memory_id, memory.author_id) for memory in unlinked]
            self.changes.record_many(actor.couple_id, "memory", memories)
            # The song goes last: a device pulling in order unlinks the memories before the song disappears.
            self.changes.record(saved.couple_id, "song", saved.id.value, saved.author_id)
