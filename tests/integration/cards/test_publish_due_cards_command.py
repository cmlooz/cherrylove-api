"""`manage.py publish_due_cards` on PostgreSQL (REQ-F-CARD-06, ADR-006 §1, ADR-013 §3, DEC-053, DEC-055)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from cherrylove.audit.infrastructure.postgres_audit_log import PostgresAuditLog
from cherrylove.cards.domain.card import CardId
from cherrylove.cards.infrastructure.due_cards import DjangoDueCards
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.application.audit_log import AuditEvent
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.clock import SystemClock
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import CREATED_AT, PUBLISH_AT, make_card, make_couple, make_user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("empty_card_table")]

PAST = CREATED_AT - timedelta(days=365)


def _couple() -> tuple[Couple, User]:
    author, partner = (make_user(f"p.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author


def _row(couple: Couple, card_id: CardId) -> CardRow:
    return CardRow.objects.for_couple(CoupleId(couple.id)).get(id=card_id.value)


def _audited(card_id: CardId) -> list[tuple[str, str, uuid.UUID | None, uuid.UUID]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, actor_type, actor_id, couple_id FROM audit_event WHERE entity_id = %s", [card_id.value]
        )
        return [(row[0], row[1], row[2], row[3]) for row in cursor.fetchall()]


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
def test_each_couple_gets_its_due_card_published_once() -> None:
    couples = [_couple(), _couple()]
    cards = [make_card(couple, author, publish_at=PAST) for couple, author in couples]
    out = StringIO()

    call_command("publish_due_cards", stdout=out)
    call_command("publish_due_cards", stdout=out)

    assert out.getvalue().split("\n")[:2] == ["published: 2", "published: 0"]
    for (couple, _), card in zip(couples, cards, strict=True):
        row = _row(couple, card.id)
        assert row.published_at is not None
        assert row.version == 2
        change = SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=card.id.value)
        assert (change.entity_type, change.author_id) == ("card", None)
        assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
        assert _audited(card.id) == [("card.published", "system", None, couple.id)]


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
def test_the_due_query_returns_ids_only_oldest_first() -> None:
    (first, first_author), (second, second_author) = _couple(), _couple()
    newer = make_card(first, first_author, publish_at=PAST + timedelta(days=1))
    older = make_card(second, second_author, publish_at=PAST)
    make_card(first, first_author, publish_at=PUBLISH_AT + timedelta(days=36500))
    make_card(first, first_author, publish_at=PAST, published_at=CREATED_AT)
    make_card(first, first_author, publish_at=PAST, deleted_at=CREATED_AT)

    with CaptureQueriesContext(connection) as queries:
        due = DjangoDueCards().list_due(SystemClock().now())

    assert due == [(older.couple_id, older.id), (newer.couple_id, newer.id)]
    [query] = queries.captured_queries
    assert "body_enc" not in query["sql"]


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
def test_a_failing_card_makes_the_command_fail_after_publishing_the_rest() -> None:
    (couple, author), (other, other_author) = _couple(), _couple()
    broken = make_card(couple, author, publish_at=PAST)
    fine = make_card(other, other_author, publish_at=PAST + timedelta(days=1))
    CardRow.objects.for_couple(CoupleId(couple.id)).filter(id=broken.id.value).update(body_enc=b"not a ciphertext")
    out = StringIO()

    with pytest.raises(CommandError, match=str(broken.id)):
        call_command("publish_due_cards", stdout=out)

    assert out.getvalue() == "published: 1\n"
    assert _row(couple, broken.id).published_at is None
    assert _row(other, fine.id).published_at is not None
    assert _audited(broken.id) == [("card.published", "system", None, couple.id)]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT outcome, changes->'reason'->>'to' FROM audit_event WHERE entity_id = %s", [broken.id.value]
        )
        assert cursor.fetchall() == [("failed", "DecryptionError")]


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
def test_a_card_is_not_published_when_the_audit_write_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author = _couple()
    card = make_card(couple, author, publish_at=PAST)

    def broken(self: PostgresAuditLog, event: AuditEvent) -> None:
        raise RuntimeError("audit is down")

    monkeypatch.setattr(PostgresAuditLog, "record", broken)
    out = StringIO()

    with pytest.raises(CommandError, match=str(card.id)):
        call_command("publish_due_cards", stdout=out)

    assert out.getvalue() == "published: 0\n"
    row = _row(couple, card.id)
    assert (row.published_at, row.version) == (None, 1)
    assert not SyncEntityIndex.objects.filter(entity_id=card.id.value).exists()
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 0
    assert _audited(card.id) == []
