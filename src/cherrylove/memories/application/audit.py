"""Memories audit events (ADR-008 §2-3): name, coordinates and description are content, so only the fact
that they changed is kept.
"""

from __future__ import annotations

import dataclasses

from cherrylove.memories.application.ports import UnlinkedMemory
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.application.audit_log import AuditEvent, classify, diff
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound

PLACE_FIELDS = classify(
    "place",
    Place,
    loggable={"id", "couple_id", "author_id", "deleted_at", "version", "created_at", "updated_at"},
    content={"name", "latitude", "longitude", "description"},
)

REJECTIONS = (NotAuthor, NotFound, EntityDeleted)


def _snapshot(place: Place) -> dict[str, object]:
    return {field.name: getattr(place, field.name) for field in dataclasses.fields(place)}


def place_change(action: str, actor: Actor, before: Place | None, after: Place) -> AuditEvent:
    return AuditEvent(
        action=action,
        actor=actor,
        entity_type="place",
        entity_id=after.id.value,
        changes=diff(PLACE_FIELDS, None if before is None else _snapshot(before), _snapshot(after)),
    )


def place_viewed(actor: Actor, place: Place) -> AuditEvent:
    return AuditEvent(action="place.viewed", actor=actor, entity_type="place", entity_id=place.id.value)


def memory_unlinked(actor: Actor, memory: UnlinkedMemory, place_id: PlaceId) -> AuditEvent:
    """`memory.updated` by whoever deletes the place, who may not be the memory's author (REQ-F-PLACE-05)."""
    return AuditEvent(
        action="memory.updated",
        actor=actor,
        entity_type="memory",
        entity_id=memory.memory_id,
        changes={
            "place_id": {"from": str(place_id), "to": None},
            "version": {"from": memory.version, "to": memory.version + 1},
        },
    )
