"""My cards, one card and the pending counter (REQ-F-CARD-05/06, ADR-005 §4, DEC-007/054/058)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from cherrylove.cards.application.audit import card_viewed
from cherrylove.cards.application.ports import CardReader
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.pagination import Page, PageRequest, Position
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import NotFound


def _position(card: Card) -> Position:
    return {"publish_at": card.publish_at.isoformat(), "id": str(card.id)}


def _key(position: Position) -> tuple[datetime, CardId]:
    # The cursor is signed by the server, so it holds exactly what `_position` wrote.
    return datetime.fromisoformat(str(position["publish_at"])), CardId(uuid.UUID(str(position["id"])))


@dataclass(frozen=True, slots=True)
class ListMyCards:
    reader: CardReader

    def execute(self, actor: Actor, page: PageRequest) -> Page[Card]:
        after = None if page.position is None else _key(page.position)
        # One extra row says whether another page follows.
        found = self.reader.list_by_author(actor.couple_id, actor.user_id, after, page.limit + 1)
        results = found[: page.limit]
        return Page(results, _position(results[-1]) if len(found) > page.limit else None)


@dataclass(frozen=True, slots=True)
class GetCard:
    reader: CardReader
    audit: AuditLog

    def execute(self, actor: Actor, card_id: uuid.UUID) -> Card:
        card = self.reader.get(actor.couple_id, CardId(card_id))
        # A read has no 410: my own tombstone is as unknown as a hidden card.
        if card is None or card.deleted_at is not None or not card.is_visible_to(actor.user_id):
            raise NotFound
        self.audit.record(card_viewed(actor, card))
        return card


@dataclass(frozen=True, slots=True)
class CountPendingCards:
    """The number alone: nothing else about the partner's scheduled cards leaves the server (DEC-007)."""

    reader: CardReader

    def execute(self, actor: Actor) -> int:
        return self.reader.count_scheduled_by_others(actor.couple_id, actor.user_id)
