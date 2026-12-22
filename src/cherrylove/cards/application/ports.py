"""Cards ports. Every method is couple-scoped (ADR-005 §3); only the due query of the publish job spans
couples, and it returns IDs alone (DEC-053).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.domain.ids import CoupleId, UserId


class CardRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId, user_id: UserId, card_id: CardId) -> Card | None:
        """Lock and return the card if `user_id` may see it: own in any state, or published and not deleted."""
        ...

    def get_by_id_for_update(self, couple_id: CoupleId, card_id: CardId) -> Card | None:
        """Lock and return the card in any state, for system jobs that act for no user (DEC-053)."""
        ...

    def add(self, card: Card) -> bool:
        """Insert the card; False, with nothing written, when its ID is already taken."""
        ...

    def save(self, card: Card) -> Card:
        """Write the card with version + 1 and return it so; at most once per transaction."""
        ...


class CardReader(Protocol):
    """Read side (CQRS-lite). "Published" means published and not deleted, by either partner; the order is
    `published_at`, then `id`, oldest first (DEC-058)."""

    def ids_published_between(self, couple_id: CoupleId, start: datetime, end: datetime) -> list[CardId]:
        """Published in `[start, end)`."""
        ...

    def count_published_before(self, couple_id: CoupleId, before: datetime) -> int: ...

    def id_published_before(self, couple_id: CoupleId, before: datetime, position: int) -> CardId | None:
        """The ID at `position` (from 0) among the cards published before `before`."""
        ...

    def get_published(self, couple_id: CoupleId, card_ids: Sequence[CardId]) -> list[Card]:
        """The published cards among `card_ids`, in that order, loaded in one batch."""
        ...

    def get(self, couple_id: CoupleId, card_id: CardId) -> Card | None:
        """The card in any state: the caller applies the visibility rule."""
        ...

    def list_by_author(
        self, couple_id: CoupleId, author_id: UserId, after: tuple[datetime, CardId] | None, limit: int
    ) -> list[Card]:
        """Up to `limit` cards of the author that are not deleted, by `(publish_at, id)` descending (DEC-058),
        starting after the `after` key."""
        ...

    def count_scheduled_by_others(self, couple_id: CoupleId, user_id: UserId) -> int:
        """Cards not written by `user_id` that are neither published nor deleted."""
        ...


class CardDraw(Protocol):
    def position(self, couple_id: CoupleId, day: date, pool_size: int) -> int:
        """A position in `range(pool_size)`, the same for a couple and date on every process (ADR-014 §4)."""
        ...


class DueCardsQuery(Protocol):
    def list_due(self, now: datetime) -> list[tuple[CoupleId, CardId]]:
        """IDs of the cards of every couple that are due at `now`, oldest `publish_at` first (DEC-053)."""
        ...
