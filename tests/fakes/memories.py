"""In-memory place ports, with the visibility rule, versioning and ordering of the real ones."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from cherrylove.memories.application.ports import UnlinkedMemory
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.domain.ids import CoupleId, UserId


@dataclass(frozen=True)
class LinkedMemory:
    id: uuid.UUID
    couple_id: CoupleId
    author_id: UserId
    place_id: PlaceId | None
    memory_date: date = date(2026, 10, 31)
    version: int = 1
    deleted_at: datetime | None = None


@dataclass
class InMemoryPlaceRepository:
    rows: dict[PlaceId, Place] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, place_id: PlaceId) -> Place | None:
        place = self.rows.get(place_id)
        if place is None or place.couple_id != couple_id or not place.is_visible_to(user_id):
            return None
        return place

    def add(self, place: Place) -> bool:
        if place.id in self.rows:
            return False
        self.rows[place.id] = place
        return True

    def save(self, place: Place) -> Place:
        saved = replace(place, version=place.version + 1)
        self.rows[place.id] = saved
        return saved


@dataclass
class InMemoryMemoryLinks:
    rows: dict[uuid.UUID, LinkedMemory] = field(default_factory=dict)

    def add(self, memory: LinkedMemory) -> LinkedMemory:
        self.rows[memory.id] = memory
        return memory

    def live(self, couple_id: CoupleId, place_id: PlaceId) -> list[LinkedMemory]:
        return [
            memory
            for memory in self.rows.values()
            if memory.couple_id == couple_id and memory.place_id == place_id and memory.deleted_at is None
        ]

    def unlink_place(self, couple_id: CoupleId, place_id: PlaceId, *, now: datetime) -> list[UnlinkedMemory]:
        found = sorted(self.live(couple_id, place_id), key=lambda memory: memory.id)
        for memory in found:
            self.rows[memory.id] = replace(memory, place_id=None, version=memory.version + 1)
        return [UnlinkedMemory(memory.id, memory.author_id, memory.version) for memory in found]


@dataclass
class InMemoryPlaceReader:
    """The read side over the same rows as the repository and the links."""

    places: InMemoryPlaceRepository
    memories: InMemoryMemoryLinks

    def get(self, couple_id: CoupleId, place_id: PlaceId) -> Place | None:
        place = self.places.rows.get(place_id)
        return None if place is None or place.couple_id != couple_id else place

    def list_live(self, couple_id: CoupleId, after: PlaceId | None, limit: int) -> list[Place]:
        live = sorted(
            (
                place
                for place in self.places.rows.values()
                if place.couple_id == couple_id
                and place.deleted_at is None
                and (after is None or place.id.value < after.value)
            ),
            key=lambda place: place.id.value,
            reverse=True,
        )
        return live[:limit]

    def memory_counts(self, couple_id: CoupleId, place_ids: Sequence[PlaceId]) -> dict[PlaceId, int]:
        counts = {place_id: len(self.memories.live(couple_id, place_id)) for place_id in place_ids}
        return {place_id: count for place_id, count in counts.items() if count}

    def memory_ids(self, couple_id: CoupleId, place_id: PlaceId) -> list[uuid.UUID]:
        found = self.memories.live(couple_id, place_id)
        return [memory.id for memory in sorted(found, key=lambda m: (m.memory_date, m.id), reverse=True)]
