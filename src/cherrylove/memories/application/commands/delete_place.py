"""Delete own place and unlink its memories (REQ-F-PLACE-05, REQ-F-SYNC-05, ADR-009 §4): a tombstone;
repeating it has no effect (DEC-057).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.memories.application.audit import REJECTIONS, memory_unlinked, place_change
from cherrylove.memories.application.ports import MemoryLinks, PlaceRepository
from cherrylove.memories.domain.place import PlaceId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangedEntity, ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class DeletePlace:
    uow: UnitOfWork
    clock: Clock
    places: PlaceRepository
    links: MemoryLinks
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, actor: Actor, place_id: uuid.UUID) -> None:
        rejections = recording_rejections(
            self.audit, actor, entity_type="place", entity_id=place_id, action="place.deleted", errors=REJECTIONS
        )
        with rejections, self.uow.atomic():
            # Not parsed: the contract has no 400 here, and an ID that is not a UUIDv7 finds no place.
            locked = self.places.get_for_update(actor.couple_id, actor.user_id, PlaceId(place_id))
            if locked is None:
                raise NotFound
            now = self.clock.now()
            deleted = locked.delete(actor.user_id, now=now)
            if deleted == locked:
                return
            saved = self.places.save(deleted)
            unlinked = self.links.unlink_place(actor.couple_id, saved.id, now=now)
            events = [memory_unlinked(actor, memory, "place_id", saved.id.value) for memory in unlinked]
            self.audit.record_many([*events, place_change("place.deleted", actor, locked, saved)])
            memories = [ChangedEntity(memory.memory_id, memory.author_id) for memory in unlinked]
            self.changes.record_many(actor.couple_id, "memory", memories)
            # The place goes last: a device pulling in order unlinks the memories before the place disappears.
            self.changes.record(saved.couple_id, "place", saved.id.value, saved.author_id)
