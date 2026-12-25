"""The place entity and its policies (REQ-F-PLACE-01/05, ADR-005 §4, DEC-072)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId, Uuid7

COORDINATE_STEP = Decimal("0.000001")


class PlaceId(Uuid7):
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Place:
    id: PlaceId
    couple_id: CoupleId
    author_id: UserId
    name: str
    latitude: Decimal
    longitude: Decimal
    description: str | None
    deleted_at: datetime | None
    # Never changed here after `create`: the repository adds 1 on save (DEC-055).
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(  # noqa: PLR0913 - keyword-only, one per field the author sets
        cls,
        *,
        id: PlaceId,
        couple_id: CoupleId,
        author_id: UserId,
        name: str,
        latitude: Decimal,
        longitude: Decimal,
        description: str | None,
        now: datetime,
    ) -> Place:
        return cls(
            id=id,
            couple_id=couple_id,
            author_id=author_id,
            name=name,
            latitude=latitude.quantize(COORDINATE_STEP),
            longitude=longitude.quantize(COORDINATE_STEP),
            description=description or None,
            deleted_at=None,
            version=1,
            created_at=now,
            updated_at=now,
        )

    def is_visible_to(self, user_id: UserId) -> bool:
        # The author also sees their own tombstones: callers answer 410 for them.
        return user_id == self.author_id or self.deleted_at is None

    def edit(  # noqa: PLR0913 - keyword-only, one per field the author sets
        self,
        user_id: UserId,
        *,
        name: str,
        latitude: Decimal,
        longitude: Decimal,
        description: str | None,
        now: datetime,
    ) -> Place:
        """Replaces the whole record; `self` when nothing differs."""
        self._require_author(user_id)
        if self.deleted_at is not None:
            raise EntityDeleted
        edited = replace(
            self,
            name=name,
            latitude=latitude.quantize(COORDINATE_STEP),
            longitude=longitude.quantize(COORDINATE_STEP),
            description=description or None,
        )
        return self if edited == self else replace(edited, updated_at=now)

    def delete(self, user_id: UserId, *, now: datetime) -> Place:
        self._require_author(user_id)
        if self.deleted_at is not None:
            return self
        return replace(self, deleted_at=now, updated_at=now)

    def _require_author(self, user_id: UserId) -> None:
        # Visibility first, so a hidden place never leaks its existence (ADR-005 §4).
        if not self.is_visible_to(user_id):
            raise NotFound
        if user_id != self.author_id:
            raise NotAuthor
