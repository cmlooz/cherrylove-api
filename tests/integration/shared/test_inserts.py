"""Insert under a client-chosen ID (ADR-001 §3): a taken ID leaves the caller's transaction usable."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any, cast

import pytest
from django.db import IntegrityError, transaction

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.mappers import to_columns
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.shared.infrastructure.inserts import insert_unless_taken
from tests.integration.cards.factories import PUBLISH_AT, card_cipher, make_card, make_couple, make_user

pytestmark = pytest.mark.integration


def _row(card: Card) -> CardRow:
    return CardRow(**cast("dict[str, Any]", to_columns(card, card_cipher())))


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db
def test_a_taken_id_gives_false_and_the_transaction_goes_on() -> None:
    author = make_user("a@example.com")
    couple = make_couple(author)
    card = make_card(couple, author)
    with transaction.atomic():
        assert insert_unless_taken(_row(card), primary_key="cards_card_pkey") is False
        other = make_card(couple, author)
    assert CardRow.objects.for_couple(card.couple_id).filter(id=other.id.value).exists()


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db
def test_any_other_integrity_error_is_raised() -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author)
    early = replace(card, id=CardId(uuid.uuid7()), published_at=PUBLISH_AT - timedelta(seconds=1))
    with pytest.raises(IntegrityError, match="cards_card_published_after_due"):
        insert_unless_taken(_row(early), primary_key="cards_card_pkey")
