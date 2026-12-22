"""My cards pages and card visibility (IMPL-API-001 F3.6; REQ-F-CARD-05, ADR-005 §4, DEC-054/058)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cherrylove.cards.application.queries.cards import GetCard, ListMyCards
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.application.pagination import PageRequest
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.cards import InMemoryCardReader, InMemoryCardRepository
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))


def _actor(tail: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, tail))
    return InMemoryActorResolver(Membership(user_id, COUPLE, "es")).resolve(user_id)


AUTHOR, PARTNER = _actor(2), _actor(3)


def _card(rows: InMemoryCardRepository, tail: int, *, published: bool = False, deleted: bool = False) -> Card:
    card = Card(
        id=CardId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=COUPLE,
        author_id=AUTHOR.user_id,
        body="te quiero",
        publish_at=DEFAULT_NOW + timedelta(days=1),
        published_at=DEFAULT_NOW if published else None,
        deleted_at=DEFAULT_NOW if deleted else None,
        version=1,
        created_at=DEFAULT_NOW,
        updated_at=DEFAULT_NOW,
    )
    rows.add(card)
    return card


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.parametrize(("limit", "pages"), [(2, [2, 2, 1]), (5, [5]), (6, [5])])
def test_pages_end_with_a_null_position(limit: int, pages: list[int]) -> None:
    rows = InMemoryCardRepository()
    cards = [_card(rows, tail) for tail in range(10, 15)]
    query = ListMyCards(InMemoryCardReader(rows))

    seen: list[CardId] = []
    sizes: list[int] = []
    position = None
    while True:
        page = query.execute(AUTHOR, PageRequest(position, limit))
        seen += [card.id for card in page.results]
        sizes.append(len(page.results))
        position = page.next_position
        if position is None:
            break

    assert sizes == pages
    assert seen == sorted((card.id for card in cards), key=lambda card_id: card_id.value, reverse=True)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(
    ("viewer", "published", "deleted", "visible"),
    [
        (AUTHOR, False, False, True),
        (AUTHOR, True, False, True),
        (AUTHOR, False, True, False),
        (PARTNER, True, False, True),
        (PARTNER, False, False, False),
        (PARTNER, False, True, False),
    ],
)
def test_who_can_open_a_card(viewer: Actor, published: bool, deleted: bool, visible: bool) -> None:
    rows, audit = InMemoryCardRepository(), InMemoryAuditLog()
    card = _card(rows, 10, published=published, deleted=deleted)
    query = GetCard(InMemoryCardReader(rows), audit)

    if visible:
        assert query.execute(viewer, card.id.value) == card
    else:
        with pytest.raises(NotFound):
            query.execute(viewer, card.id.value)

    assert [event.action for event in audit.events] == (["card.viewed"] if visible else [])
