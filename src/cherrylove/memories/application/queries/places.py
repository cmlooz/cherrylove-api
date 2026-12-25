"""The map list and one place (REQ-F-PLACE-02/03, ADR-009 §4)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.memories.application.audit import place_viewed
from cherrylove.memories.application.ports import PlaceReader
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.pagination import Page, PageRequest
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class PlaceSummary:
    place: Place
    memory_count: int


@dataclass(frozen=True, slots=True)
class PlaceDetail:
    place: Place
    memory_ids: list[uuid.UUID]

    @property
    def memory_count(self) -> int:
        return len(self.memory_ids)


@dataclass(frozen=True, slots=True)
class ListPlaces:
    reader: PlaceReader

    def execute(self, actor: Actor, page: PageRequest) -> Page[PlaceSummary]:
        # The cursor is signed by the server, so it holds exactly what was written below.
        after = None if page.position is None else PlaceId(uuid.UUID(str(page.position["id"])))
        # One extra row says whether another page follows.
        found = self.reader.list_live(actor.couple_id, after, page.limit + 1)
        places = found[: page.limit]
        counts = self.reader.memory_counts(actor.couple_id, [place.id for place in places])
        results = [PlaceSummary(place, counts.get(place.id, 0)) for place in places]
        return Page(results, {"id": str(places[-1].id)} if len(found) > page.limit else None)


@dataclass(frozen=True, slots=True)
class GetPlace:
    reader: PlaceReader
    audit: AuditLog

    def execute(self, actor: Actor, place_id: uuid.UUID) -> PlaceDetail:
        place = self.reader.get(actor.couple_id, PlaceId(place_id))
        # A read has no 410: a tombstone is as unknown as an ID that never existed.
        if place is None or place.deleted_at is not None:
            raise NotFound
        detail = PlaceDetail(place, self.reader.memory_ids(actor.couple_id, place.id))
        self.audit.record(place_viewed(actor, place))
        return detail
