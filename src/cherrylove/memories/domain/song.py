"""The song entity and its policies (REQ-F-SONG-01/05/08, ADR-005 §4, DEC-072)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId, Uuid7


class SongId(Uuid7):
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Song:
    id: SongId
    couple_id: CoupleId
    author_id: UserId
    title: str
    source: SongSource
    note: str | None
    deleted_at: datetime | None
    # Never changed here after `create`: the repository adds 1 on save (DEC-055).
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(  # noqa: PLR0913 - keyword-only, one per field the author sets
        cls,
        *,
        id: SongId,
        couple_id: CoupleId,
        author_id: UserId,
        title: str,
        source: SongSource,
        note: str | None,
        now: datetime,
    ) -> Song:
        return cls(
            id=id,
            couple_id=couple_id,
            author_id=author_id,
            title=title,
            source=source,
            note=note or None,
            deleted_at=None,
            version=1,
            created_at=now,
            updated_at=now,
        )

    def is_visible_to(self, user_id: UserId) -> bool:
        # The author also sees their own tombstones: callers answer 410 for them.
        return user_id == self.author_id or self.deleted_at is None

    def edit(self, user_id: UserId, *, title: str, source: SongSource, note: str | None, now: datetime) -> Song:
        """Replaces the whole record; `self` when nothing differs."""
        self._require_author(user_id)
        if self.deleted_at is not None:
            raise EntityDeleted
        edited = replace(self, title=title, source=source, note=note or None)
        return self if edited == self else replace(edited, updated_at=now)

    def delete(self, user_id: UserId, *, now: datetime) -> Song:
        self._require_author(user_id)
        if self.deleted_at is not None:
            return self
        return replace(self, deleted_at=now, updated_at=now)

    def _require_author(self, user_id: UserId) -> None:
        # Visibility first, so a hidden song never leaks its existence (ADR-005 §4).
        if not self.is_visible_to(user_id):
            raise NotFound
        if user_id != self.author_id:
            raise NotAuthor
