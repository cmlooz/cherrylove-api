"""In-memory CardRepository with the visibility rule and versioning of the real one."""

from __future__ import annotations

from collections.abc import Sequence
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
class InMemoryCardReader:
    """The read side over the same rows as the repository."""

    cards: InMemoryCardRepository

    def _published(self, couple_id: CoupleId) -> list[tuple[datetime, Card]]:
        found = [
            (card.published_at, card)
            for card in self.cards.rows.values()
            if card.couple_id == couple_id and card.published_at is not None and card.deleted_at is None
        ]
        return sorted(found, key=lambda pair: (pair[0], pair[1].id.value))

    def ids_published_between(self, couple_id: CoupleId, start: datetime, end: datetime) -> list[CardId]:
        return [card.id for at, card in self._published(couple_id) if start <= at < end]

    def count_published_before(self, couple_id: CoupleId, before: datetime) -> int:
        return sum(at < before for at, _ in self._published(couple_id))

    def id_published_before(self, couple_id: CoupleId, before: datetime, position: int) -> CardId | None:
        pool = [card.id for at, card in self._published(couple_id) if at < before]
        return pool[position] if position < len(pool) else None

    def get_published(self, couple_id: CoupleId, card_ids: Sequence[CardId]) -> list[Card]:
        found = {card.id: card for _, card in self._published(couple_id)}
        return [found[card_id] for card_id in card_ids if card_id in found]

    def get(self, couple_id: CoupleId, card_id: CardId) -> Card | None:
        return self.cards.get_by_id_for_update(couple_id, card_id)

    def list_by_author(
        self, couple_id: CoupleId, author_id: UserId, after: tuple[datetime, CardId] | None, limit: int
    ) -> list[Card]:
        own = sorted(
            (
                card
                for card in self.cards.rows.values()
                if card.couple_id == couple_id and card.author_id == author_id and card.deleted_at is None
            ),
            key=lambda card: (card.publish_at, card.id.value),
            reverse=True,
        )
        if after is not None:
            own = [card for card in own if (card.publish_at, card.id.value) < (after[0], after[1].value)]
        return own[:limit]

    def count_scheduled_by_others(self, couple_id: CoupleId, user_id: UserId) -> int:
        return sum(
            card.couple_id == couple_id
            and card.author_id != user_id
            and card.published_at is None
            and card.deleted_at is None
            for card in self.cards.rows.values()
        )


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
