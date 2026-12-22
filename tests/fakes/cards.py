"""In-memory CardRepository with the visibility rule and versioning of the real one."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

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

    def add(self, card: Card) -> bool:
        if card.id in self.rows:
            return False
        self.rows[card.id] = card
        return True

    def save(self, card: Card) -> Card:
        saved = replace(card, version=card.version + 1)
        self.rows[card.id] = saved
        return saved
