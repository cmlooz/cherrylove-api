"""The card entity and its policies (REQ-F-CARD-05, REQ-F-CARD-06, REQ-F-CARD-07, ADR-005 §4)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from cherrylove.cards.domain.errors import CardAlreadyPublished
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId, Uuid7


class CardId(Uuid7):
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Card:
    id: CardId
    couple_id: CoupleId
    author_id: UserId
    body: str
    publish_at: datetime
    published_at: datetime | None
    deleted_at: datetime | None
    # Never changed here after `schedule`: the repository adds 1 on save (DEC-055).
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def schedule(  # noqa: PLR0913 - keyword-only, one per field the author sets
        cls,
        *,
        id: CardId,
        couple_id: CoupleId,
        author_id: UserId,
        body: str,
        publish_at: datetime,
        now: datetime,
    ) -> Card:
        return cls(
            id=id,
            couple_id=couple_id,
            author_id=author_id,
            body=body,
            publish_at=publish_at,
            published_at=None,
            deleted_at=None,
            version=1,
            created_at=now,
            updated_at=now,
        )

    def is_visible_to(self, user_id: UserId) -> bool:
        # The author also sees their own tombstones: callers answer 410 for them.
        if user_id == self.author_id:
            return True
        return self.published_at is not None and self.deleted_at is None

    def is_due(self, now: datetime) -> bool:
        return self.published_at is None and self.deleted_at is None and self.publish_at <= now

    def edit(self, user_id: UserId, *, body: str, publish_at: datetime, now: datetime) -> Card:
        self._require_author(user_id)
        if self.deleted_at is not None:
            raise EntityDeleted
        if body == self.body and publish_at == self.publish_at:
            return self
        if self.published_at is not None:
            raise CardAlreadyPublished
        return replace(self, body=body, publish_at=publish_at, updated_at=now)

    def delete(self, user_id: UserId, *, now: datetime) -> Card:
        self._require_author(user_id)
        if self.deleted_at is not None:
            return self
        if self.published_at is not None:
            raise CardAlreadyPublished
        return replace(self, deleted_at=now, updated_at=now)

    def publish(self, *, now: datetime) -> Card:
        if not self.is_due(now):
            return self
        return replace(self, published_at=now, updated_at=now)

    def _require_author(self, user_id: UserId) -> None:
        # Visibility first, so a hidden card never leaks its existence (ADR-005 §4).
        if not self.is_visible_to(user_id):
            raise NotFound
        if user_id != self.author_id:
            raise NotAuthor
