"""Publish due cards use case (REQ-F-CARD-06, ADR-006 §1, ADR-013 §3, DEC-055)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import pytest

from cherrylove.cards.application.commands.publish_due_cards import PublishDueCards, PublishedDueCards
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.application.audit_log import AuditEvent
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.cards import InMemoryCardRepository, InMemoryDueCards
from tests.fakes.change_recorder import InMemoryChangeRecorder, RecordedChange
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.unit_of_work import InMemoryUnitOfWork

BODY = "a secret only for you"
COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
AUTHOR = UserId(uuid7_at(DEFAULT_NOW, 2))


def _card(tail: int, *, due_in: timedelta = timedelta(hours=-1)) -> Card:
    return Card.schedule(
        id=CardId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=COUPLE,
        author_id=AUTHOR,
        body=BODY,
        publish_at=DEFAULT_NOW + due_in,
        now=DEFAULT_NOW - timedelta(days=1),
    )


@dataclass
class StaleDueCards:
    """What was listed before the cards changed."""

    cards: list[Card]

    def list_due(self, now: datetime) -> list[tuple[CoupleId, CardId]]:
        return [(card.couple_id, card.id) for card in self.cards]


class FailingCardRepository(InMemoryCardRepository):
    broken: CardId

    def save(self, card: Card) -> Card:
        if card.id == self.broken:
            raise RuntimeError(f"row values: {card.body}")
        return super().save(card)


class World:
    def __init__(self, *cards: Card, repository: InMemoryCardRepository | None = None) -> None:
        self.cards = InMemoryCardRepository() if repository is None else repository
        self.cards.rows.update({card.id: card for card in cards})
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.uow = InMemoryUnitOfWork()
        self.use_case = PublishDueCards(
            self.uow, FixedClock(), InMemoryDueCards(self.cards), self.cards, self.changes, self.audit
        )


@pytest.mark.req("REQ-F-CARD-06")
def test_a_due_card_is_published_and_one_not_due_is_untouched() -> None:
    due, later = _card(10), _card(11, due_in=timedelta(seconds=1))
    world = World(due, later)

    assert world.use_case.execute() == PublishedDueCards(1, ())

    published = world.cards.rows[due.id]
    assert (published.published_at, published.version) == (DEFAULT_NOW, 2)
    assert world.cards.rows[later.id] == later
    assert world.changes.changes == [RecordedChange(COUPLE, "card", due.id.value, None)]
    [event] = world.audit.events
    assert (event.action, event.actor, event.resolved_actor_type) == ("card.published", None, "system")
    assert (event.couple_id, event.entity_id) == (COUPLE, due.id.value)
    assert BODY not in repr(event)


@pytest.mark.req("REQ-F-CARD-06")
def test_running_it_again_has_no_effect() -> None:
    world = World(_card(10))
    world.use_case.execute()

    assert world.use_case.execute() == PublishedDueCards(0, ())
    assert (len(world.changes.changes), len(world.audit.events)) == (1, 1)


@pytest.mark.req("REQ-F-CARD-06")
def test_a_card_gone_or_changed_after_the_listing_is_skipped() -> None:
    listed = [_card(10), _card(11), _card(12), _card(13)]
    gone, deleted, postponed, published = listed
    now_rows = [
        replace(deleted, deleted_at=DEFAULT_NOW),
        replace(postponed, publish_at=DEFAULT_NOW + timedelta(days=1)),
        replace(published, published_at=DEFAULT_NOW),
    ]
    world = World(*now_rows)
    use_case = replace(world.use_case, due=StaleDueCards(listed))

    assert use_case.execute() == PublishedDueCards(0, ())
    assert gone.id not in world.cards.rows
    assert [world.cards.rows[card.id] for card in now_rows] == now_rows
    assert (world.changes.changes, world.audit.events) == ([], [])


@pytest.mark.req("REQ-F-CARD-06")
def test_one_failure_does_not_block_the_others_and_is_logged_without_text(caplog: pytest.LogCaptureFixture) -> None:
    broken, fine = _card(10, due_in=timedelta(hours=-2)), _card(11)
    repository = FailingCardRepository()
    repository.broken = broken.id
    world = World(broken, fine, repository=repository)

    with caplog.at_level(logging.ERROR, logger="cherrylove.cards"):
        result = world.use_case.execute()

    assert result == PublishedDueCards(1, (broken.id,))
    assert world.cards.rows[fine.id].published_at == DEFAULT_NOW
    assert (world.uow.commits, world.uow.rollbacks) == (2, 1)
    [record] = caplog.records
    logged = vars(record)
    assert (logged["card_id"], logged["couple_id"], logged["error"]) == (str(broken.id), str(COUPLE), "RuntimeError")
    assert record.exc_info is None
    assert BODY not in repr(logged)
    [event] = [event for event in world.audit.events if event.outcome == "failed"]
    assert (event.action, event.actor, event.resolved_actor_type) == ("card.published", None, "system")
    assert (event.couple_id, event.entity_id) == (COUPLE, broken.id.value)
    assert event.changes == {"reason": {"from": None, "to": "RuntimeError"}}
    assert BODY not in repr(event)


class FailingAuditLog(InMemoryAuditLog):
    def record(self, event: AuditEvent) -> None:
        if event.outcome == "failed":
            raise OSError(f"row values: {BODY}")
        super().record(event)


@pytest.mark.req("REQ-F-CARD-06")
def test_a_failing_failure_audit_does_not_stop_the_next_card(caplog: pytest.LogCaptureFixture) -> None:
    broken, fine = _card(10, due_in=timedelta(hours=-2)), _card(11)
    repository = FailingCardRepository()
    repository.broken = broken.id
    world = World(broken, fine, repository=repository)
    use_case = replace(world.use_case, audit=FailingAuditLog())

    with caplog.at_level(logging.ERROR, logger="cherrylove.cards"):
        result = use_case.execute()

    assert result == PublishedDueCards(1, (broken.id,))
    assert world.cards.rows[fine.id].published_at == DEFAULT_NOW
    assert (world.uow.commits, world.uow.rollbacks) == (1, 2)
    _, record = caplog.records
    logged = vars(record)
    assert (logged["card_id"], logged["couple_id"], logged["error"]) == (str(broken.id), str(COUPLE), "OSError")
    assert record.exc_info is None
    assert BODY not in repr(logged)
