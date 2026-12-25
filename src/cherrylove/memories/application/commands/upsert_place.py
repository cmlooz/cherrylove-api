"""Create or replace a place by its client ID (REQ-F-PLACE-01/05, REQ-F-SYNC-03/05; ADR-006 §1).

A write that changes nothing has no effect, so retries are safe (DEC-059).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from cherrylove.memories.application.audit import REJECTIONS, place_change
from cherrylove.memories.application.ports import PlaceReader, PlaceRepository
from cherrylove.memories.application.queries.places import PlaceDetail
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True, kw_only=True)
class UpsertPlaceCommand:
    actor: Actor
    place_id: uuid.UUID
    name: str
    latitude: Decimal
    longitude: Decimal
    description: str | None = None
    # Accepted and unused: the `overwrote_newer` hint that needs it belongs to F7.3.
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class UpsertedPlace:
    detail: PlaceDetail
    created: bool


@dataclass(frozen=True, slots=True)
class UpsertPlace:
    uow: UnitOfWork
    clock: Clock
    places: PlaceRepository
    reader: PlaceReader
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, command: UpsertPlaceCommand) -> UpsertedPlace:
        actor = command.actor
        place_id = PlaceId.parse(command.place_id, self.clock, pointer="/place_id")
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="place",
            entity_id=place_id.value,
            action="place.created",
            errors=REJECTIONS,
        )
        with rejections as attempt, self.uow.atomic():
            locked = self.places.get_for_update(actor.couple_id, actor.user_id, place_id)
            if locked is None:
                created = self._create(command, place_id)
                if created is not None:
                    return UpsertedPlace(PlaceDetail(created, []), created=True)
                locked = self.places.get_for_update(actor.couple_id, actor.user_id, place_id)
                if locked is None:
                    raise NotFound
            attempt.action = "place.updated"
            place = self._edit(command, locked)
            detail = PlaceDetail(place, self.reader.memory_ids(actor.couple_id, place_id))
            return UpsertedPlace(detail, created=False)

    def _create(self, command: UpsertPlaceCommand, place_id: PlaceId) -> Place | None:
        """None when the ID is already taken."""
        actor = command.actor
        place = Place.create(
            id=place_id,
            couple_id=actor.couple_id,
            author_id=actor.user_id,
            name=command.name,
            latitude=command.latitude,
            longitude=command.longitude,
            description=command.description,
            now=self.clock.now(),
        )
        if not self.places.add(place):
            return None
        self.audit.record(place_change("place.created", actor, None, place))
        self.changes.record(place.couple_id, "place", place.id.value, place.author_id)
        return place

    def _edit(self, command: UpsertPlaceCommand, locked: Place) -> Place:
        actor = command.actor
        edited = locked.edit(
            actor.user_id,
            name=command.name,
            latitude=command.latitude,
            longitude=command.longitude,
            description=command.description,
            now=self.clock.now(),
        )
        if edited == locked:
            return locked
        saved = self.places.save(edited)
        self.audit.record(place_change("place.updated", actor, locked, saved))
        self.changes.record(saved.couple_id, "place", saved.id.value, saved.author_id)
        return saved
