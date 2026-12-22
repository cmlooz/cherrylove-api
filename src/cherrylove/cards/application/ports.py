"""Cards ports. Every method is couple-scoped (ADR-005 §3); only the due query of the publish job spans
couples, and it returns IDs alone (DEC-053).
"""

from __future__ import annotations

from datetime import datetime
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


class DueCardsQuery(Protocol):
    def list_due(self, now: datetime) -> list[tuple[CoupleId, CardId]]:
        """IDs of the cards of every couple that are due at `now`, oldest `publish_at` first (DEC-053)."""
        ...
