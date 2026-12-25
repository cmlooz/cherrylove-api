"""Create or edit a scheduled card by its client ID (REQ-F-CARD-05/07, REQ-F-SYNC-03/05; ADR-006 §1).

A `publish_at` already past publishes the card in the same transaction (DEC-052). A write that changes
nothing has no effect, so retries are safe (DEC-059).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from cherrylove.cards.application.audit import REJECTIONS, card_change, card_published
from cherrylove.cards.application.ports import CardRepository
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True, kw_only=True)
class UpsertCardCommand:
    actor: Actor
    card_id: uuid.UUID
    body: str
    publish_at: datetime
    # Accepted and unused: the `overwrote_newer` hint that needs it belongs to F7.3.
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class UpsertedCard:
    card: Card
    created: bool


@dataclass(frozen=True, slots=True)
class UpsertCard:
    uow: UnitOfWork
    clock: Clock
    cards: CardRepository
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, command: UpsertCardCommand) -> UpsertedCard:
        actor = command.actor
        card_id = CardId.parse(command.card_id, self.clock, pointer="/card_id")
        rejections = recording_rejections(
            self.audit,
            actor,
            entity_type="card",
            entity_id=card_id.value,
            action="card.created",
            errors=REJECTIONS,
        )
        with rejections as attempt, self.uow.atomic():
            locked = self.cards.get_for_update(actor.couple_id, actor.user_id, card_id)
            if locked is None:
                created = self._create(command, card_id)
                if created is not None:
                    return UpsertedCard(created, created=True)
                locked = self.cards.get_for_update(actor.couple_id, actor.user_id, card_id)
                if locked is None:
                    raise NotFound
            attempt.action = "card.updated"
            return UpsertedCard(self._edit(command, locked), created=False)

    def _create(self, command: UpsertCardCommand, card_id: CardId) -> Card | None:
        """None when the ID is already taken."""
        actor, now = command.actor, self.clock.now()
        scheduled = Card.schedule(
            id=card_id,
            couple_id=actor.couple_id,
            author_id=actor.user_id,
            body=command.body,
            publish_at=command.publish_at,
            now=now,
        )
        card = scheduled.publish(now=now)
        if not self.cards.add(card):
            return None
        self.changes.record(card.couple_id, "card", card.id.value, card.author_id)
        self.audit.record(card_change("card.created", actor, None, scheduled))
        if card.published_at is not None:
            self.audit.record(card_published(card, actor))
        return card

    def _edit(self, command: UpsertCardCommand, locked: Card) -> Card:
        actor, now = command.actor, self.clock.now()
        edited = locked.edit(actor.user_id, body=command.body, publish_at=command.publish_at, now=now)
        published = edited.publish(now=now)
        if published == locked:
            return locked
        saved = self.cards.save(published)
        self.changes.record(saved.couple_id, "card", saved.id.value, saved.author_id)
        if edited is not locked:
            self.audit.record(card_change("card.updated", actor, locked, edited))
        if published is not edited:
            self.audit.record(card_published(saved, actor))
        return saved
