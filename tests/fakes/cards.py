"""In-memory CardRepository with the visibility rule and versioning of the real one."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.domain.ids import CoupleId, UserId


@dataclass
class InMemoryCardRepository:
    rows: dict[CardId, Card] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, card_id: CardId) -> Card | None:
        card = self.rows.get(card_id)
        if card is None or card.couple_id != couple_id or not card.is_visible_to(user_id):
            return None
        return card

    def get_by_id_for_update(self, couple_id: CoupleId, card_id: CardId) -> Card | None:
        card = self.rows.get(card_id)
        return None if card is None or card.couple_id != couple_id else card

    def add(self, card: Card) -> bool:
        if card.id in self.rows:
            return False
        self.rows[card.id] = card
        return True

    def save(self, card: Card) -> Card:
        saved = replace(card, version=card.version + 1)
        self.rows[card.id] = saved
        return saved


@dataclass
class InMemoryDueCards:
    """The due query over the same rows as the repository."""

    cards: InMemoryCardRepository

    def list_due(self, now: datetime) -> list[tuple[CoupleId, CardId]]:
        due = sorted(
            (card for card in self.cards.rows.values() if card.is_due(now)),
            key=lambda card: (card.publish_at, card.id.value),
        )
        return [(card.couple_id, card.id) for card in due]
