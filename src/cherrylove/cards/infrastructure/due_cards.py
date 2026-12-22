"""The due-cards query of the publish job (REQ-F-CARD-06, ADR-013 §3).

The only cross-couple read of cards: it returns IDs and never loads a body (DEC-053).
"""

from __future__ import annotations

from datetime import datetime

from cherrylove.cards.domain.card import CardId
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.shared.domain.ids import CoupleId


class DjangoDueCards:
    def list_due(self, now: datetime) -> list[tuple[CoupleId, CardId]]:
        # The two null filters are the condition of the partial index cards_card_publish_due_idx.
        rows = (
            CardRow.unscoped.filter(published_at__isnull=True, deleted_at__isnull=True, publish_at__lte=now)
            .order_by("publish_at", "id")
            .values_list("couple_id", "id")
        )
        return [(CoupleId(couple_id), CardId(card_id)) for couple_id, card_id in rows]
