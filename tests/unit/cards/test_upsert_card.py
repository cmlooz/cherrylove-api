"""Upsert card use case (IMPL-API-001 F3.3; REQ-F-CARD-05/07, REQ-F-SYNC-03/05)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from cherrylove.cards.application.commands.upsert_card import UpsertCard, UpsertCardCommand, UpsertedCard
from cherrylove.cards.domain.errors import CardAlreadyPublished
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import EntityDeleted, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.cards import InMemoryCardRepository
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.unit_of_work import InMemoryUnitOfWork

FUTURE = DEFAULT_NOW + timedelta(days=1)
PAST = DEFAULT_NOW - timedelta(days=1)
CARD = uuid7_at(DEFAULT_NOW, 100)
BODY = "a secret only for you"


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.cards = InMemoryCardRepository()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = UpsertCard(InMemoryUnitOfWork(), self.clock, self.cards, self.changes, self.audit)

    def put(
        self,
        actor: Actor = AUTHOR,
        *,
        body: str = BODY,
        publish_at: object = FUTURE,
        card_id: uuid.UUID = CARD,
    ) -> UpsertedCard:
        command = UpsertCardCommand(actor=actor, card_id=card_id, body=body, publish_at=publish_at)  # type: ignore[arg-type]
        return self.use_case.execute(command)

    def actions(self) -> list[str]:
        return [event.action for event in self.audit.events]


@pytest.mark.req("REQ-F-CARD-05")
def test_create_stores_a_scheduled_card_and_records_it_once() -> None:
    world = World()
    result = world.put()
    assert (result.created, result.card.version, result.card.published_at) == (True, 1, None)
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("card", CARD, AUTHOR.user_id)
    ]
    assert world.actions() == ["card.created"]
    assert world.audit.events[0].changes["body"] == {"changed": True}


@pytest.mark.req("REQ-F-CARD-06")
def test_create_with_a_past_date_publishes_at_version_one() -> None:
    world = World()
    card = world.put(publish_at=PAST).card
    assert (card.published_at, card.version) == (DEFAULT_NOW, 1)
    assert world.actions() == ["card.created", "card.published"]
    assert len(world.changes.changes) == 1


@pytest.mark.req("REQ-F-CARD-07")
def test_edit_adds_one_to_the_version() -> None:
    world = World()
    world.put()
    result = world.put(body="changed")
    assert (result.created, result.card.body, result.card.version) == (False, "changed", 2)
    assert world.actions() == ["card.created", "card.updated"]
    assert world.audit.events[-1].changes["version"] == {"from": 1, "to": 2}
    assert len(world.changes.changes) == 2


@pytest.mark.req("REQ-F-CARD-06")
def test_edit_with_a_past_date_publishes_and_adds_one_only_once() -> None:
    world = World()
    world.put()
    card = world.put(publish_at=PAST).card
    assert (card.version, card.published_at) == (2, DEFAULT_NOW)
    assert world.actions() == ["card.created", "card.updated", "card.published"]
    updated, published = world.audit.events[1:]
    assert updated.changes["version"] == {"from": 1, "to": 2}
    # The publication belongs to its own event only.
    assert "published_at" not in updated.changes
    assert list(published.changes) == ["published_at"]
    assert len(world.changes.changes) == 2


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.parametrize("publish_at", [FUTURE, PAST], ids=["scheduled", "published"])
def test_an_identical_put_has_no_effect(publish_at: object) -> None:
    world = World()
    first = world.put(publish_at=publish_at).card
    events = world.actions()
    result = world.put(publish_at=publish_at)
    assert (result.created, result.card) == (False, first)
    assert world.actions() == events
    assert len(world.changes.changes) == 1


@pytest.mark.req("REQ-F-CARD-06")
def test_an_identical_put_on_a_due_card_publishes_it_without_an_update_event() -> None:
    world = World()
    world.put()
    world.clock.advance(timedelta(days=2))
    assert world.put().card.version == 2
    assert world.actions() == ["card.created", "card.published"]


@pytest.mark.req("REQ-F-CARD-07")
def test_the_partner_cannot_edit_a_published_card() -> None:
    world = World()
    world.put(publish_at=PAST)
    with pytest.raises(NotAuthor):
        world.put(PARTNER, body="mine now")
    _assert_rejected(world, "card.updated", "not_author")


@pytest.mark.req("REQ-F-CARD-07")
def test_a_published_card_is_read_only() -> None:
    world = World()
    world.put(publish_at=PAST)
    with pytest.raises(CardAlreadyPublished):
        world.put(publish_at=PAST, body="changed")
    _assert_rejected(world, "card.updated", "card_already_published")


@pytest.mark.req("REQ-F-SYNC-05")
def test_a_deleted_card_cannot_come_back() -> None:
    world = World()
    card = world.put().card
    world.cards.save(card.delete(AUTHOR.user_id, now=DEFAULT_NOW))
    with pytest.raises(EntityDeleted):
        world.put()
    _assert_rejected(world, "card.updated", "entity_deleted")


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize("intruder", [PARTNER, STRANGER], ids=["partner-scheduled", "another-couple"])
def test_an_id_i_cannot_see_does_not_exist(intruder: Actor) -> None:
    world = World()
    world.put()
    with pytest.raises(NotFound):
        world.put(intruder)
    _assert_rejected(world, "card.created", "not_found")


@pytest.mark.req("REQ-F-SYNC-03")
def test_an_id_that_is_not_a_uuid7_is_a_field_error_and_is_not_audited() -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.put(card_id=uuid.uuid4())
    assert (raised.value.pointer, raised.value.field_code) == ("/card_id", "invalid_uuid_version")
    assert (world.audit.events, world.audit.rejected, world.cards.rows) == ([], [], {})


def _assert_rejected(world: World, action: str, reason: str) -> None:
    [event] = world.audit.rejected
    assert (event.action, event.outcome, event.entity_id) == (action, "rejected", CARD)
    assert event.changes == {"reason": {"from": None, "to": reason}}
    assert BODY not in repr(world.audit.events + world.audit.rejected)
