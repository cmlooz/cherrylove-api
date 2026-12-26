"""Read-side adapters of memories, places and songs (CQRS-lite): every query is scoped by the couple (ADR-005 §3)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from django.db.models import Count, QuerySet
from django.db.models.fields.tuple_lookups import Tuple, TupleLessThan

from cherrylove.memories.domain.memory import Memory, MemoryId
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.infrastructure.mappers import memory_to_domain, place_to_domain, song_to_domain
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.application.cipher import Cipher
from cherrylove.shared.domain.ids import CoupleId


def _live_memories(couple_id: CoupleId) -> QuerySet[MemoryRow]:
    return MemoryRow.objects.for_couple(couple_id).filter(deleted_at__isnull=True)


class DjangoMemoryReader:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get(self, couple_id: CoupleId, memory_id: MemoryId) -> Memory | None:
        row = MemoryRow.objects.for_couple(couple_id).filter(id=memory_id.value).first()
        return None if row is None else memory_to_domain(row, self._cipher)

    def list_live(self, couple_id: CoupleId, after: tuple[date, MemoryId] | None, limit: int) -> list[Memory]:
        rows = _live_memories(couple_id)
        if after is not None:
            # One row comparison, `(memory_date, id) < (...)`, so the gallery index bounds the scan.
            memory_date, memory_id = after
            rows = rows.filter(TupleLessThan(Tuple("memory_date", "id"), (memory_date, memory_id.value)))
        return [memory_to_domain(row, self._cipher) for row in rows.order_by("-memory_date", "-id")[:limit]]


class DjangoPlaceReader:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get(self, couple_id: CoupleId, place_id: PlaceId) -> Place | None:
        row = PlaceRow.objects.for_couple(couple_id).filter(id=place_id.value).first()
        return None if row is None else place_to_domain(row, self._cipher)

    def list_live(self, couple_id: CoupleId, after: PlaceId | None, limit: int) -> list[Place]:
        rows = PlaceRow.objects.for_couple(couple_id).filter(deleted_at__isnull=True)
        if after is not None:
            rows = rows.filter(id__lt=after.value)
        return [place_to_domain(row, self._cipher) for row in rows.order_by("-id")[:limit]]

    def memory_counts(self, couple_id: CoupleId, place_ids: Sequence[PlaceId]) -> dict[PlaceId, int]:
        linked = _live_memories(couple_id).filter(place_id__in=[place_id.value for place_id in place_ids])
        totals = {row["place_id"]: row["total"] for row in linked.values("place_id").annotate(total=Count("id"))}
        return {place_id: totals[place_id.value] for place_id in place_ids if place_id.value in totals}

    def memory_ids(self, couple_id: CoupleId, place_id: PlaceId) -> list[uuid.UUID]:
        linked = _live_memories(couple_id).filter(place_id=place_id.value)
        return list(linked.order_by("-memory_date", "-id").values_list("id", flat=True))


class DjangoSongReader:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get(self, couple_id: CoupleId, song_id: SongId) -> Song | None:
        row = SongRow.objects.for_couple(couple_id).filter(id=song_id.value).first()
        return None if row is None else song_to_domain(row, self._cipher)

    def list_live(self, couple_id: CoupleId, after: SongId | None, limit: int) -> list[Song]:
        rows = SongRow.objects.for_couple(couple_id).filter(deleted_at__isnull=True)
        if after is not None:
            rows = rows.filter(id__lt=after.value)
        return [song_to_domain(row, self._cipher) for row in rows.order_by("-id")[:limit]]

    def memory_ids(self, couple_id: CoupleId, song_ids: Sequence[SongId]) -> dict[SongId, list[uuid.UUID]]:
        # Django sends no query for an empty `__in`.
        linked = _live_memories(couple_id).filter(song_id__in=[song_id.value for song_id in song_ids])
        found: defaultdict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
        for song_id, memory_id in linked.order_by("-memory_date", "-id").values_list("song_id", "id"):
            found[song_id].append(memory_id)
        return {song_id: found[song_id.value] for song_id in song_ids if song_id.value in found}
