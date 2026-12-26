"""Delete own memory and drop its file (REQ-F-MEM-07, REQ-F-SYNC-05, ADR-007 §6): a tombstone; repeating it
has no effect (DEC-057). Its song and place are not touched.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.memories.application.audit import FILE_REJECTIONS, memory_change
from cherrylove.memories.application.ports import MediaFiles, MemoryRepository
from cherrylove.memories.domain.memory import MemoryId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class DeleteMemory:
    uow: UnitOfWork
    clock: Clock
    memories: MemoryRepository
    media: MediaFiles
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, actor: Actor, memory_id: uuid.UUID) -> None:
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="memory",
            entity_id=memory_id,
            action="memory.deleted",
            errors=FILE_REJECTIONS,
        )
        with rejections, self.uow.atomic():
            # Not parsed: the contract has no 400 here, and an ID that is not a UUIDv7 finds no memory.
            locked = self.memories.get_for_update(actor.couple_id, actor.user_id, MemoryId(memory_id))
            if locked is None:
                raise NotFound
            deleted = locked.delete(actor.user_id, now=self.clock.now())
            if deleted == locked:
                return
            saved = self.memories.save(deleted)
            self.audit.record(memory_change("memory.deleted", actor, locked, saved))
            if locked.media.media_id is not None:
                self.media.detach(actor, locked.media.media_id)
            self.changes.record(saved.couple_id, "memory", saved.id.value, saved.author_id)
