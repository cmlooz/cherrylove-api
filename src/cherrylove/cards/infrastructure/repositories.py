"""PostgreSQL adapter of the CardRepository port."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, cast

import psycopg
from django.db import IntegrityError, transaction
from django.db.models import Q

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.mappers import to_columns, to_domain
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.shared.application.cipher import Cipher
from cherrylove.shared.domain.ids import CoupleId, UserId

PRIMARY_KEY = "cards_card_pkey"


class DjangoCardRepository:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def get_for_update(self, couple_id: CoupleId, user_id: UserId, card_id: CardId) -> Card | None:
        visible = Q(author_id=user_id.value) | Q(published_at__isnull=False, deleted_at__isnull=True)
        row = CardRow.objects.for_couple(couple_id).select_for_update().filter(visible, id=card_id.value).first()
        return None if row is None else to_domain(row, self._cipher)

    def get_by_id_for_update(self, couple_id: CoupleId, card_id: CardId) -> Card | None:
        row = CardRow.objects.for_couple(couple_id).select_for_update().filter(id=card_id.value).first()
        return None if row is None else to_domain(row, self._cipher)

    def add(self, card: Card) -> bool:
        row = self._row(card)
        try:
            with transaction.atomic():  # savepoint: the caller's transaction survives a taken ID
                row.save(force_insert=True)
        except IntegrityError as error:
            cause = error.__cause__
            if isinstance(cause, psycopg.errors.UniqueViolation) and cause.diag.constraint_name == PRIMARY_KEY:
                return False
            raise
        return True

    def save(self, card: Card) -> Card:
        saved = replace(card, version=card.version + 1)
        self._row(saved).save(force_update=True)
        return saved

    def _row(self, card: Card) -> CardRow:
        return CardRow(**cast("dict[str, Any]", to_columns(card, self._cipher)))
