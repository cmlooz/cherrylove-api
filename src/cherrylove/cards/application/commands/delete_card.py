"""Delete a scheduled card (REQ-F-CARD-07, REQ-F-SYNC-05): a tombstone; repeating it has no effect (DEC-057)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.cards.application.audit import REJECTIONS, card_change
from cherrylove.cards.application.ports import CardRepository
from cherrylove.cards.domain.card import CardId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class DeleteCard:
    uow: UnitOfWork
    clock: Clock
    cards: CardRepository
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, actor: Actor, card_id: uuid.UUID) -> None:
        rejections = recording_rejections(
            self.audit, actor, entity_type="card", entity_id=card_id, action="card.deleted", errors=REJECTIONS
        )
        with rejections, self.uow.atomic():
            # Not parsed: the contract has no 400 here, and an ID that is not a UUIDv7 finds no card.
            locked = self.cards.get_for_update(actor.couple_id, actor.user_id, CardId(card_id))
            if locked is None:
                raise NotFound
            deleted = locked.delete(actor.user_id, now=self.clock.now())
            if deleted == locked:
                return
            saved = self.cards.save(deleted)
            self.changes.record(saved.couple_id, "card", saved.id.value, saved.author_id)
            self.audit.record(card_change("card.deleted", actor, locked, deleted))
