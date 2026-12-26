"""Delete card use case (IMPL-API-001 F3.3; REQ-F-CARD-07, REQ-F-SYNC-05)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from cherrylove.cards.application.commands.delete_card import DeleteCard
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.domain.errors import CardAlreadyPublished
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.cards import InMemoryCardRepository
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.unit_of_work import InMemoryUnitOfWork

CARD = uuid7_at(DEFAULT_NOW, 100)
BODY = "a secret only for you"


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self, *, published: bool = False) -> None:
        card = Card.schedule(
            id=CardId(CARD),
            couple_id=AUTHOR.couple_id,
            author_id=AUTHOR.user_id,
            body=BODY,
            publish_at=DEFAULT_NOW + timedelta(days=-1 if published else 1),
            now=DEFAULT_NOW,
        ).publish(now=DEFAULT_NOW)
        self.cards = InMemoryCardRepository({card.id: card})
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = DeleteCard(InMemoryUnitOfWork(), FixedClock(), self.cards, self.changes, self.audit)


@pytest.mark.req("REQ-F-CARD-07")
def test_delete_leaves_a_tombstone_recorded_and_audited() -> None:
    world = World()
    world.use_case.execute(AUTHOR, CARD)
    card = world.cards.rows[CardId(CARD)]
    assert (card.deleted_at, card.version) == (DEFAULT_NOW, 2)
    assert len(world.changes.changes) == 1
    [event] = world.audit.events
    assert event.action == "card.deleted"
    assert event.changes["version"] == {"from": 1, "to": 2}
    assert BODY not in repr(event)


@pytest.mark.req("REQ-F-SYNC-05")
def test_a_repeated_delete_has_no_effect() -> None:
    world = World()
    world.use_case.execute(AUTHOR, CARD)
    world.use_case.execute(AUTHOR, CARD)
    assert world.cards.rows[CardId(CARD)].version == 2
    assert (len(world.changes.changes), len(world.audit.events), world.audit.rejected) == (1, 1, [])


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.parametrize(
    ("published", "actor", "card_id", "error"),
    [
        (True, AUTHOR, CARD, CardAlreadyPublished),
        (True, PARTNER, CARD, NotAuthor),
        (False, PARTNER, CARD, NotFound),
        (False, STRANGER, CARD, NotFound),
        (False, AUTHOR, uuid.uuid4(), NotFound),
    ],
    ids=["published", "partner-published", "partner-scheduled", "another-couple", "not-a-uuid7"],
)
def test_a_rejected_delete_is_audited(
    published: bool, actor: Actor, card_id: uuid.UUID, error: type[Exception]
) -> None:
    world = World(published=published)
    with pytest.raises(error):
        world.use_case.execute(actor, card_id)
    [event] = world.audit.rejected
    assert (event.action, event.outcome, event.entity_id) == ("card.deleted", "rejected", card_id)
    assert (world.audit.events, world.changes.changes) == ([], [])
    assert BODY not in repr(event)
