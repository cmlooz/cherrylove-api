"""Card audit events (ADR-008 §2-3): the card text is content, so only the fact that it changed is kept."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from cherrylove.cards.domain.card import Card
from cherrylove.cards.domain.errors import CardAlreadyPublished
from cherrylove.shared.application.audit_log import AuditEvent, AuditLog, classify, diff
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId

CARD_FIELDS = classify(
    "card",
    Card,
    loggable={
        "id",
        "couple_id",
        "author_id",
        "publish_at",
        "published_at",
        "deleted_at",
        "version",
        "created_at",
        "updated_at",
    },
    content={"body"},
)

REJECTIONS = (NotAuthor, NotFound, CardAlreadyPublished, EntityDeleted)


def _snapshot(card: Card) -> dict[str, object]:
    return {field.name: getattr(card, field.name) for field in dataclasses.fields(card)}


def card_change(action: str, actor: Actor, before: Card | None, after: Card) -> AuditEvent:
    return AuditEvent(
        action=action,
        actor=actor,
        entity_type="card",
        entity_id=after.id.value,
        changes=diff(CARD_FIELDS, None if before is None else _snapshot(before), _snapshot(after)),
    )


def card_published(card: Card, actor: Actor | None = None) -> AuditEvent:
    """`card.published`, by the author's write or, without an actor, by the system (publish job)."""
    published_at = None if card.published_at is None else card.published_at.isoformat()
    return AuditEvent(
        action="card.published",
        actor=actor,
        actor_type="system" if actor is None else None,
        couple_id=card.couple_id,
        entity_type="card",
        entity_id=card.id.value,
        changes={"published_at": {"from": None, "to": published_at}},
    )


def card_publish_failed(couple_id: CoupleId, card_id: uuid.UUID, error_type: str) -> AuditEvent:
    """The publish job could not publish this card. The error type only: a message can carry row values."""
    return AuditEvent(
        action="card.published",
        outcome="failed",
        actor_type="system",
        couple_id=couple_id,
        entity_type="card",
        entity_id=card_id,
        changes={"reason": {"from": None, "to": error_type}},
    )


def card_viewed(actor: Actor, card: Card) -> AuditEvent:
    """One `card.viewed` per card shown to a partner, without content (DEC-054, ADR-008 §3)."""
    return AuditEvent(action="card.viewed", actor=actor, entity_type="card", entity_id=card.id.value)


@dataclasses.dataclass(slots=True)
class Attempt:
    action: str


@contextmanager
def recording_rejections(audit: AuditLog, actor: Actor, card_id: uuid.UUID, action: str) -> Iterator[Attempt]:
    """Audit a rejected attempt. Enter it before `uow.atomic()`, so it writes after the rollback."""
    attempt = Attempt(action)
    try:
        yield attempt
    except REJECTIONS as error:
        audit.record_rejected(
            AuditEvent(
                action=attempt.action,
                outcome="rejected",
                actor=actor,
                entity_type="card",
                entity_id=card_id,
                changes={"reason": {"from": None, "to": error.code}},
            )
        )
        raise
