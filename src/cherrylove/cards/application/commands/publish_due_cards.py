"""Publish every card whose `publish_at` has passed (REQ-F-CARD-06, ADR-006 §1, ADR-013 §3, DEC-055).

One transaction per card, locking the card before `sync_state`, as the author's write does. Running it
again has no effect.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from cherrylove.cards.application.audit import card_publish_failed, card_published
from cherrylove.cards.application.ports import CardRepository, DueCardsQuery
from cherrylove.cards.domain.card import CardId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.ids import CoupleId

logger = logging.getLogger("cherrylove.cards")


@dataclass(frozen=True, slots=True)
class PublishedDueCards:
    published: int
    failed: tuple[CardId, ...]


@dataclass(frozen=True, slots=True)
class PublishDueCards:
    uow: UnitOfWork
    clock: Clock
    due: DueCardsQuery
    cards: CardRepository
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self) -> PublishedDueCards:
        published = 0
        failed: list[CardId] = []
        for couple_id, card_id in self.due.list_due(self.clock.now()):
            outcome = self._publish_isolated(couple_id, card_id)
            if outcome is None:
                failed.append(card_id)
            elif outcome:
                published += 1
        return PublishedDueCards(published, tuple(failed))

    def _publish_isolated(self, couple_id: CoupleId, card_id: CardId) -> bool | None:
        """None when the card failed."""
        # DEC-062: isolate one item of a batch job, so one broken card does not hold back every other couple's.
        try:
            return self._publish(couple_id, card_id)
        except Exception as error:
            # The type name only: a database error message can carry row values.
            logger.error(
                "card publish failed",
                extra={"card_id": str(card_id), "couple_id": str(couple_id), "error": type(error).__name__},
            )
            self._audit_failure(couple_id, card_id, type(error).__name__)
            return None

    def _audit_failure(self, couple_id: CoupleId, card_id: CardId, error_type: str) -> None:
        """Its own transaction, after the card's rollback (ADR-008 §3)."""
        # DEC-062: audit a failed attempt after the rollback; a failing insert must not stop the batch.
        try:
            with self.uow.atomic():
                self.audit.record(card_publish_failed(couple_id, card_id.value, error_type))
        except Exception as error:
            logger.error(
                "card publish failure not audited",
                extra={"card_id": str(card_id), "couple_id": str(couple_id), "error": type(error).__name__},
            )

    def _publish(self, couple_id: CoupleId, card_id: CardId) -> bool:
        """False when the card is gone or no longer due since it was listed."""
        with self.uow.atomic():
            now = self.clock.now()
            locked = self.cards.get_by_id_for_update(couple_id, card_id)
            if locked is None or not locked.is_due(now):
                return False
            saved = self.cards.save(locked.publish(now=now))
            self.changes.record(saved.couple_id, "card", saved.id.value, None)
            self.audit.record(card_published(saved))
            return True
