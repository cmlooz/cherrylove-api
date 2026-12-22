"""Card entity policies (IMPL-API-001 F3.1; REQ-F-CARD-05, REQ-F-CARD-06, REQ-F-CARD-07, ADR-005 §4)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.domain.errors import CardAlreadyPublished
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

NOW = DEFAULT_NOW
LATER = NOW + timedelta(hours=1)
TOMORROW = NOW + timedelta(days=1)
AUTHOR = UserId(uuid7_at(NOW, 1))
PARTNER = UserId(uuid7_at(NOW, 2))
COUPLE = CoupleId(uuid7_at(NOW, 3))
CARD = CardId(uuid7_at(NOW, 4))


def scheduled(body: str = "hello", publish_at_offset: timedelta = timedelta(days=1)) -> Card:
    return Card.schedule(
        id=CARD,
        couple_id=COUPLE,
        author_id=AUTHOR,
        body=body,
        publish_at=NOW + publish_at_offset,
        now=NOW,
    )


def published() -> Card:
    return scheduled(publish_at_offset=timedelta()).publish(now=NOW)


def deleted() -> Card:
    return scheduled().delete(AUTHOR, now=NOW)


@pytest.mark.req("REQ-F-CARD-05")
def test_a_new_card_is_at_version_1_unpublished_and_not_deleted() -> None:
    card = scheduled()
    assert (card.id, card.couple_id, card.author_id) == (CARD, COUPLE, AUTHOR)
    assert card.publish_at == TOMORROW
    assert card.version == 1
    assert card.published_at is None
    assert card.deleted_at is None
    assert card.created_at == card.updated_at == NOW


@pytest.mark.req("REQ-F-CARD-05")
def test_the_body_is_kept_exactly_as_given() -> None:
    body = "  hello \n"
    card = scheduled(body)
    assert card.body == body
    assert card.edit(AUTHOR, body="bye  ", publish_at=card.publish_at, now=LATER).body == "bye  "


@pytest.mark.req("REQ-F-CARD-06")
def test_a_past_publish_at_is_accepted_without_publishing() -> None:
    card = scheduled(publish_at_offset=-timedelta(days=1))
    assert card.publish_at == NOW - timedelta(days=1)
    assert card.published_at is None


@pytest.mark.req("REQ-F-CARD-06")
def test_the_author_sees_their_own_card_in_every_state() -> None:
    assert scheduled().is_visible_to(AUTHOR)
    assert published().is_visible_to(AUTHOR)
    assert deleted().is_visible_to(AUTHOR)


@pytest.mark.req("REQ-F-CARD-06")
def test_the_partner_sees_a_published_card() -> None:
    assert published().is_visible_to(PARTNER)


@pytest.mark.req("REQ-F-CARD-06")
def test_the_partner_does_not_see_a_scheduled_card() -> None:
    assert not scheduled().is_visible_to(PARTNER)


@pytest.mark.req("REQ-F-CARD-06")
def test_the_partner_does_not_see_a_deleted_card() -> None:
    assert not deleted().is_visible_to(PARTNER)
    assert not replace(published(), deleted_at=NOW).is_visible_to(PARTNER)


@pytest.mark.req("REQ-F-CARD-06")
def test_a_card_is_due_from_its_publish_at_on() -> None:
    card = scheduled()
    assert not card.is_due(TOMORROW - timedelta(microseconds=1))
    assert card.is_due(TOMORROW)
    assert card.is_due(TOMORROW + timedelta(seconds=1))


@pytest.mark.req("REQ-F-CARD-06")
def test_published_and_deleted_cards_are_never_due() -> None:
    assert not published().is_due(TOMORROW)
    assert not deleted().is_due(TOMORROW)


@pytest.mark.req("REQ-F-CARD-06")
def test_publishing_a_due_card_stamps_it_and_keeps_the_version() -> None:
    card = scheduled().publish(now=TOMORROW)
    assert card.published_at == card.updated_at == TOMORROW
    assert card.version == 1


@pytest.mark.req("REQ-F-CARD-06")
def test_publishing_a_card_that_is_not_due_changes_nothing() -> None:
    card = scheduled()
    assert card.publish(now=NOW) is card
    tombstone = deleted()
    assert tombstone.publish(now=TOMORROW) is tombstone


@pytest.mark.req("REQ-F-CARD-06")
def test_publishing_twice_keeps_the_first_publication() -> None:
    card = published()
    assert card.publish(now=LATER) is card


@pytest.mark.req("REQ-F-CARD-05")
def test_the_author_edits_a_scheduled_card() -> None:
    card = scheduled().edit(AUTHOR, body="new", publish_at=LATER, now=LATER)
    assert (card.body, card.publish_at, card.updated_at) == ("new", LATER, LATER)
    assert card.created_at == NOW
    assert card.published_at is None
    assert card.version == 1


@pytest.mark.req("REQ-F-CARD-05")
def test_an_edit_of_only_the_publish_at_is_applied() -> None:
    card = scheduled().edit(AUTHOR, body="hello", publish_at=LATER, now=LATER)
    assert (card.publish_at, card.updated_at) == (LATER, LATER)


@pytest.mark.req("REQ-F-CARD-05")
def test_an_edit_with_nothing_different_returns_the_same_card() -> None:
    card = scheduled()
    assert card.edit(AUTHOR, body=card.body, publish_at=card.publish_at, now=LATER) is card


@pytest.mark.req("REQ-F-CARD-07")
def test_an_identical_edit_of_a_published_card_returns_the_same_card() -> None:
    card = published()
    assert card.edit(AUTHOR, body=card.body, publish_at=card.publish_at, now=LATER) is card


@pytest.mark.req("REQ-F-CARD-07")
def test_a_published_card_rejects_a_new_body() -> None:
    card = published()
    with pytest.raises(CardAlreadyPublished):
        card.edit(AUTHOR, body="new", publish_at=card.publish_at, now=LATER)


@pytest.mark.req("REQ-F-CARD-07")
def test_a_published_card_rejects_a_new_publish_at() -> None:
    card = published()
    with pytest.raises(CardAlreadyPublished):
        card.edit(AUTHOR, body=card.body, publish_at=TOMORROW, now=LATER)


@pytest.mark.req("REQ-F-CARD-05")
def test_the_author_cannot_edit_a_deleted_card() -> None:
    card = deleted()
    with pytest.raises(EntityDeleted):
        card.edit(AUTHOR, body=card.body, publish_at=card.publish_at, now=LATER)


@pytest.mark.req("REQ-F-CARD-05")
def test_the_author_deletes_a_scheduled_card() -> None:
    card = scheduled().delete(AUTHOR, now=LATER)
    assert card.deleted_at == card.updated_at == LATER
    assert card.version == 1


@pytest.mark.req("REQ-F-CARD-05")
def test_deleting_a_deleted_card_changes_nothing() -> None:
    card = deleted()
    assert card.delete(AUTHOR, now=LATER) is card


@pytest.mark.req("REQ-F-CARD-07")
def test_a_published_card_cannot_be_deleted() -> None:
    with pytest.raises(CardAlreadyPublished):
        published().delete(AUTHOR, now=LATER)


@pytest.mark.req("REQ-F-CARD-06")
def test_the_partner_cannot_learn_that_a_scheduled_card_exists() -> None:
    card = scheduled()
    with pytest.raises(NotFound):
        card.edit(PARTNER, body="new", publish_at=LATER, now=LATER)
    with pytest.raises(NotFound):
        card.delete(PARTNER, now=LATER)


@pytest.mark.req("REQ-F-CARD-07")
def test_the_partner_is_not_the_author_of_a_published_card() -> None:
    card = published()
    with pytest.raises(NotAuthor):
        card.edit(PARTNER, body="new", publish_at=LATER, now=LATER)
    with pytest.raises(NotAuthor):
        card.delete(PARTNER, now=LATER)


@pytest.mark.req("REQ-F-CARD-06")
def test_the_partner_cannot_learn_that_a_deleted_card_exists() -> None:
    card = deleted()
    with pytest.raises(NotFound):
        card.edit(PARTNER, body="new", publish_at=LATER, now=LATER)
    with pytest.raises(NotFound):
        card.delete(PARTNER, now=LATER)
