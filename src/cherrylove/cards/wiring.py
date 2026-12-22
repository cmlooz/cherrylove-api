"""Composition root of the cards module (ADR-002 §1): plain constructors, no DI library."""

from __future__ import annotations

from functools import cache

from django.conf import settings

from cherrylove.audit.application.public import audit_log
from cherrylove.cards.application.commands.delete_card import DeleteCard
from cherrylove.cards.application.commands.publish_due_cards import PublishDueCards
from cherrylove.cards.application.commands.upsert_card import UpsertCard
from cherrylove.cards.infrastructure.due_cards import DjangoDueCards
from cherrylove.cards.infrastructure.repositories import DjangoCardRepository
from cherrylove.shared.infrastructure.clock import SystemClock
from cherrylove.shared.infrastructure.crypto.aes_gcm import AesGcmCipher, Kek
from cherrylove.shared.infrastructure.crypto.dek_store import DjangoDekStore
from cherrylove.shared.infrastructure.django_unit_of_work import DjangoUnitOfWork
from cherrylove.sync.application.public import change_recorder


@cache
def _cipher() -> AesGcmCipher:
    """One per process, so its cache of unwrapped data keys is reused."""
    return AesGcmCipher(DjangoDekStore(), Kek.from_base64(settings.KEK), SystemClock())


def upsert_card() -> UpsertCard:
    return UpsertCard(
        DjangoUnitOfWork(), SystemClock(), DjangoCardRepository(_cipher()), change_recorder(), audit_log()
    )


def delete_card() -> DeleteCard:
    return DeleteCard(
        DjangoUnitOfWork(), SystemClock(), DjangoCardRepository(_cipher()), change_recorder(), audit_log()
    )


def publish_due_cards() -> PublishDueCards:
    return PublishDueCards(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoDueCards(),
        DjangoCardRepository(_cipher()),
        change_recorder(),
        audit_log(),
    )
