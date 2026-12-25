"""Memories ports. Every method is couple-scoped (ADR-005 §3)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.domain.ids import CoupleId, UserId


class PlaceRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId, user_id: UserId, place_id: PlaceId) -> Place | None:
        """Lock and return the place if `user_id` may see it: live, or their own in any state."""
        ...

    def add(self, place: Place) -> bool:
        """Insert the place; False, with nothing written, when its ID is already taken."""
        ...

    def save(self, place: Place) -> Place:
        """Write the place with version + 1 and return it so; at most once per transaction."""
        ...


@dataclass(frozen=True, slots=True)
class UnlinkedMemory:
    memory_id: uuid.UUID
    author_id: UserId
    # The version before the unlink.
    version: int


class MemoryLinks(Protocol):
    def unlink_place(self, couple_id: CoupleId, place_id: PlaceId, *, now: datetime) -> list[UnlinkedMemory]:
        """Lock the live memories of the place, clear their link with version + 1 and return them by ID."""
        ...


class PlaceReader(Protocol):
    """Read side (CQRS-lite). Memory counts and IDs include the live memories of both partners."""

    def get(self, couple_id: CoupleId, place_id: PlaceId) -> Place | None:
        """The place in any state: the caller applies the visibility rule."""
        ...

    def list_live(self, couple_id: CoupleId, after: PlaceId | None, limit: int) -> list[Place]:
        """Up to `limit` live places by `id` descending, starting after `after`."""
        ...

    def memory_counts(self, couple_id: CoupleId, place_ids: Sequence[PlaceId]) -> dict[PlaceId, int]:
        """Places without memories are absent."""
        ...

    def memory_ids(self, couple_id: CoupleId, place_id: PlaceId) -> list[uuid.UUID]:
        """In gallery order: `(memory_date, id)` descending."""
        ...
