"""The memory entity and its policies (REQ-F-MEM-01/07/08/10, ADR-005 §4, DEC-072)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum

from cherrylove.memories.domain.place import PlaceId
from cherrylove.memories.domain.song import SongId
from cherrylove.shared.domain.errors import EntityDeleted, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId, Uuid7


class MemoryId(Uuid7):
    __slots__ = ()


class MediaKind(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"


@dataclass(frozen=True, slots=True)
class MemoryMedia:
    """A stored file or an https link, never both (DATA-001 §4)."""

    kind: MediaKind
    media_id: uuid.UUID | None = None
    external_url: str | None = None

    def __post_init__(self) -> None:
        if (self.media_id is None) == (self.external_url is None):
            raise FieldError("", "exactly_one_required")
        if self.external_url is not None and not self.external_url.startswith("https://"):
            raise FieldError("/external_url", "not_https")


@dataclass(frozen=True, slots=True, kw_only=True)
class Memory:
    id: MemoryId
    couple_id: CoupleId
    author_id: UserId
    memory_date: date
    media: MemoryMedia
    description: str | None
    song_id: SongId | None
    place_id: PlaceId | None
    deleted_at: datetime | None
    # Never changed here after `create`: the repository adds 1 on save (DEC-055).
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(  # noqa: PLR0913 - keyword-only, one per field the author sets
        cls,
        *,
        id: MemoryId,
        couple_id: CoupleId,
        author_id: UserId,
        memory_date: date,
        media: MemoryMedia,
        description: str | None,
        song_id: SongId | None,
        place_id: PlaceId | None,
        now: datetime,
    ) -> Memory:
        return cls(
            id=id,
            couple_id=couple_id,
            author_id=author_id,
            memory_date=memory_date,
            media=media,
            description=description or None,
            song_id=song_id,
            place_id=place_id,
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
        memory_date: date,
        media: MemoryMedia,
        description: str | None,
        song_id: SongId | None,
        place_id: PlaceId | None,
        now: datetime,
    ) -> Memory:
        """Replaces the whole record; `self` when nothing differs."""
        self._require_author(user_id)
        if self.deleted_at is not None:
            raise EntityDeleted
        edited = replace(
            self,
            memory_date=memory_date,
            media=media,
            description=description or None,
            song_id=song_id,
            place_id=place_id,
        )
        return self if edited == self else replace(edited, updated_at=now)

    def delete(self, user_id: UserId, *, now: datetime) -> Memory:
        self._require_author(user_id)
        if self.deleted_at is not None:
            return self
        return replace(self, deleted_at=now, updated_at=now)

    def _require_author(self, user_id: UserId) -> None:
        # Visibility first, so a hidden memory never leaks its existence (ADR-005 §4).
        if not self.is_visible_to(user_id):
            raise NotFound
        if user_id != self.author_id:
            raise NotAuthor
