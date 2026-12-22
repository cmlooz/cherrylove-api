"""The cards_card table (IMPL-API-001 F3.2; REQ-N-SEC-05, REQ-F-CARD-07, DATA-001 §4, ADR-009 §3)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import DatabaseError, IntegrityError, connections, transaction

from cherrylove.cards.infrastructure.mappers import to_domain
from cherrylove.cards.infrastructure.orm import Card as CardRow
from tests.integration.cards.factories import PUBLISH_AT, card_cipher, make_card, make_couple, make_user

pytestmark = pytest.mark.integration
DBS = ["default", "maintenance"]


@pytest.mark.req("REQ-N-SEC-05")
@pytest.mark.django_db
def test_the_body_is_stored_encrypted_and_the_mapper_reads_it_back() -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author, body="meet me by the river")
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT body_enc FROM cards_card WHERE id = %s", [card.id.value])
        row = cursor.fetchone()
    assert row is not None
    assert b"meet me by the river" not in bytes(row[0])
    stored = CardRow.objects.for_couple(card.couple_id).get(id=card.id.value)
    assert to_domain(stored, card_cipher()) == card


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db
@pytest.mark.parametrize(
    "update",
    [
        r"UPDATE cards_card SET body_enc = '\x00'::bytea WHERE id = %s",
        "UPDATE cards_card SET publish_at = publish_at - interval '1 hour' WHERE id = %s",
        "UPDATE cards_card SET deleted_at = now() WHERE id = %s",
    ],
    ids=["body_enc", "publish_at", "deleted_at"],
)
def test_a_published_card_is_read_only(update: str) -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author, published_at=PUBLISH_AT)
    with (
        pytest.raises(DatabaseError, match="read-only"),
        transaction.atomic(),
        connections["default"].cursor() as cursor,
    ):
        cursor.execute(update, [card.id.value])


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db
def test_one_update_may_edit_and_publish() -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author)
    rows = CardRow.objects.for_couple(card.couple_id).filter(id=card.id.value)
    assert rows.update(body_enc=b"edited", published_at=PUBLISH_AT) == 1


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(databases=DBS, transaction=True)
def test_the_maintenance_role_purges_a_published_card() -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author, published_at=PUBLISH_AT)
    with connections["maintenance"].cursor() as cursor:
        cursor.execute("DELETE FROM cards_card WHERE id = %s", [card.id.value])
        assert cursor.rowcount == 1


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_the_author_must_be_a_member_of_the_couple() -> None:
    member, outsider = make_user("a@example.com"), make_user("b@example.com")
    couple = make_couple(member)
    make_couple(outsider)
    with pytest.raises(IntegrityError, match="cards_card_author_membership_fk"), transaction.atomic():
        make_card(couple, outsider)


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db
def test_a_card_is_never_published_before_it_is_due() -> None:
    author = make_user("a@example.com")
    card = make_card(make_couple(author), author)
    rows = CardRow.objects.for_couple(card.couple_id).filter(id=card.id.value)
    with pytest.raises(IntegrityError, match="cards_card_published_after_due"), transaction.atomic():
        rows.update(published_at=PUBLISH_AT - timedelta(seconds=1))


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db
def test_the_data_model_indexes_exist() -> None:
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'cards_card'")
        indexes = dict(cursor.fetchall())
    assert "(couple_id, published_at)" in indexes["cards_card_couple_pub_idx"]
    assert "(couple_id, author_id, publish_at)" in indexes["cards_card_couple_author_idx"]
    due = indexes["cards_card_publish_due_idx"]
    assert "(publish_at) WHERE" in due
    assert "published_at IS NULL" in due
    assert "deleted_at IS NULL" in due
