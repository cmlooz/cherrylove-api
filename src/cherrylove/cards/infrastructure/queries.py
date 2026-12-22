"""Read-side adapter of cards (CQRS-lite): every query is scoped by the couple (ADR-005 §3)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from django.db.models import QuerySet

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.mappers import to_domain
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.shared.application.cipher import Cipher
from cherrylove.shared.domain.ids import CoupleId


def _published(couple_id: CoupleId) -> QuerySet[CardRow]:
    """Published and not deleted, in DEC-058 order."""
    return (
        CardRow.objects.for_couple(couple_id)
        .filter(published_at__isnull=False, deleted_at__isnull=True)
        .order_by("published_at", "id")
    )


class DjangoCardReader:
    def __init__(self, cipher: Cipher) -> None:
        self._cipher = cipher

    def ids_published_between(self, couple_id: CoupleId, start: datetime, end: datetime) -> list[CardId]:
        rows = _published(couple_id).filter(published_at__gte=start, published_at__lt=end)
        return [CardId(card_id) for card_id in rows.values_list("id", flat=True)]

    def count_published_before(self, couple_id: CoupleId, before: datetime) -> int:
        return _published(couple_id).filter(published_at__lt=before).count()

    def id_published_before(self, couple_id: CoupleId, before: datetime, position: int) -> CardId | None:
        rows = _published(couple_id).filter(published_at__lt=before).values_list("id", flat=True)
        return next((CardId(card_id) for card_id in rows[position : position + 1]), None)

    def get_published(self, couple_id: CoupleId, card_ids: Sequence[CardId]) -> list[Card]:
        found = _published(couple_id).filter(id__in=[card_id.value for card_id in card_ids])
        rows = {row.id: row for row in found}
        return [to_domain(rows[card_id.value], self._cipher) for card_id in card_ids if card_id.value in rows]
