"""PUT and DELETE /api/v1/cards/{card_id} (IMPL-API-001 F3.3; REQ-F-CARD-05/07, REQ-F-SYNC-03/05)."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client

from cherrylove.audit.infrastructure.postgres_audit_log import PostgresAuditLog
from cherrylove.cards.domain.card import Card
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.cards.infrastructure.repositories import DjangoCardRepository
from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.application.audit_log import AuditEvent
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import make_couple, make_user

pytestmark = pytest.mark.integration

FUTURE = "2100-01-01T12:00:00Z"
PAST = "2020-01-01T12:00:00Z"


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"c.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _url(card_id: uuid.UUID) -> str:
    return f"/api/v1/cards/{card_id}"


def _put(client: Client, user: User, card_id: uuid.UUID, *, body: str = "hello", publish_at: str = FUTURE) -> Any:
    return client.put(
        _url(card_id), {"body": body, "publish_at": publish_at}, content_type="application/json", headers=_bearer(user)
    )


def _delete(client: Client, user: User, card_id: uuid.UUID) -> Any:
    return client.delete(_url(card_id), headers=_bearer(user))


def _audited(card_id: uuid.UUID) -> list[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT action, outcome FROM audit_event WHERE entity_id = %s ORDER BY id", [card_id])
        return [(action, outcome) for action, outcome in cursor.fetchall()]


def _break_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: PostgresAuditLog, event: AuditEvent) -> None:
        raise RuntimeError("audit is down")

    monkeypatch.setattr(PostgresAuditLog, "record", broken)


def _stored(couple: Couple, card_id: uuid.UUID) -> dict[str, Any]:
    rows = CardRow.objects.for_couple(CoupleId(couple.id))
    return dict(rows.values("body_enc", "publish_at", "version", "deleted_at").get(id=card_id))


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
def test_create_edit_and_delete(client: Client) -> None:
    couple, author, _ = _couple()
    card_id = uuid.uuid7()
    text = "  te quiero \n"

    created = _put(client, author, card_id, body=text)
    assert created.status_code == 201
    card = created.json()
    assert (card["id"], card["author_id"], card["version"]) == (str(card_id), str(author.id), 1)
    assert (card["body"], card["publish_at"], card["published_at"]) == (text, FUTURE, None)
    assert SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=card_id).entity_type == "card"

    edited = _put(client, author, card_id, body="changed")
    assert (edited.status_code, edited.json()["version"]) == (200, 2)
    assert _put(client, author, card_id, body="changed").json()["version"] == 2

    assert _delete(client, author, card_id).status_code == 204
    assert _delete(client, author, card_id).status_code == 204
    gone = _put(client, author, card_id)
    assert (gone.status_code, gone.json()["code"]) == (410, "entity_deleted")

    assert CardRow.objects.for_couple(CoupleId(couple.id)).get(id=card_id).version == 3
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 3
    assert _audited(card_id) == [
        ("card.created", "success"),
        ("card.updated", "success"),
        ("card.deleted", "success"),
        ("card.updated", "rejected"),
    ]


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(transaction=True)
def test_a_published_card_is_read_only_and_only_its_author_may_try(client: Client) -> None:
    _, author, partner = _couple()
    card_id = uuid.uuid7()
    created = _put(client, author, card_id, publish_at=PAST)
    assert created.status_code == 201
    assert created.json()["published_at"] is not None
    assert _put(client, author, card_id, publish_at=PAST).status_code == 200

    conflict = _put(client, author, card_id, publish_at=PAST, body="changed")
    assert (conflict.status_code, conflict.json()["code"]) == (409, "card_already_published")
    assert _delete(client, author, card_id).status_code == 409
    forbidden = _put(client, partner, card_id)
    assert (forbidden.status_code, forbidden.json()["code"]) == (403, "not_author")
    assert _delete(client, partner, card_id).status_code == 403


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_a_card_i_cannot_see_is_not_found(client: Client) -> None:
    _, author, partner = _couple()
    _, stranger, _ = _couple()
    card_id = uuid.uuid7()
    assert _put(client, author, card_id).status_code == 201
    for intruder in (partner, stranger):
        assert _put(client, intruder, card_id).status_code == 404
        assert _delete(client, intruder, card_id).status_code == 404
    assert _delete(client, author, uuid.uuid4()).status_code == 404
    assert ("card.created", "rejected") in _audited(card_id)


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("payload", "pointer", "code"),
    [
        ({"body": " \n\t ", "publish_at": FUTURE}, "/body", "too_short"),
        ({"body": "a" * 2001, "publish_at": FUTURE}, "/body", "too_long"),
        ({"body": "hi", "publish_at": "2100-01-01T12:00:00"}, "/publish_at", "invalid_format"),
    ],
    ids=["whitespace", "too-long", "no-offset"],
)
def test_invalid_input(client: Client, payload: dict[str, str], pointer: str, code: str) -> None:
    _, author, _ = _couple()
    response = client.put(_url(uuid.uuid7()), payload, content_type="application/json", headers=_bearer(author))
    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": pointer, "code": code}]


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db(transaction=True)
def test_an_id_that_is_not_a_uuid7_is_rejected(client: Client) -> None:
    _, author, _ = _couple()
    response = _put(client, author, uuid.uuid4())
    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/card_id", "code": "invalid_uuid_version"}]


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db(transaction=True)
def test_an_id_with_the_maximum_timestamp_is_rejected(client: Client) -> None:
    _, author, _ = _couple()
    response = _put(client, author, uuid.UUID("ffffffff-ffff-7fff-bfff-ffffffffffff"))
    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"pointer": "/card_id", "code": "timestamp_too_far_ahead", "params": {"max_hours": 24}}
    ]


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_both_methods_need_a_token(client: Client) -> None:
    url = _url(uuid.uuid7())
    assert client.put(url, {}, content_type="application/json").status_code == 401
    assert client.delete(url).status_code == 401


@pytest.mark.req("REQ-F-SYNC-05")
@pytest.mark.django_db(transaction=True)
def test_nothing_is_written_when_the_audit_write_fails(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author, _ = _couple()
    card_id = uuid.uuid7()

    _break_audit(monkeypatch)
    assert _put(client, author, card_id).status_code == 500
    assert not CardRow.objects.for_couple(CoupleId(couple.id)).filter(id=card_id).exists()
    assert not SyncEntityIndex.objects.filter(entity_id=card_id).exists()
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 0
    assert _audited(card_id) == []


@pytest.mark.req("REQ-F-SYNC-05")
@pytest.mark.django_db(transaction=True)
def test_an_edit_is_not_written_when_the_audit_write_fails(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author, _ = _couple()
    card_id = uuid.uuid7()
    assert _put(client, author, card_id).status_code == 201
    before = _stored(couple, card_id)

    _break_audit(monkeypatch)
    response = _put(client, author, card_id, body="changed", publish_at="2101-01-01T12:00:00Z")

    assert response.status_code == 500
    assert _stored(couple, card_id) == before
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
    assert _audited(card_id) == [("card.created", "success")]


@pytest.mark.req("REQ-F-SYNC-05")
@pytest.mark.django_db(transaction=True)
def test_a_delete_is_not_written_when_the_audit_write_fails(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author, _ = _couple()
    card_id = uuid.uuid7()
    assert _put(client, author, card_id).status_code == 201
    before = _stored(couple, card_id)
    assert before["deleted_at"] is None

    _break_audit(monkeypatch)

    assert _delete(client, author, card_id).status_code == 500
    assert _stored(couple, card_id) == before
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
    assert _audited(card_id) == [("card.created", "success")]


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db(transaction=True)
def test_two_simultaneous_creates_give_one_card(monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author, _ = _couple()
    card_id = uuid.uuid7()
    headers = _bearer(author)
    both_found_nothing = threading.Barrier(2, timeout=10)
    add = DjangoCardRepository.add
    statuses: list[int] = []

    def add_together(self: DjangoCardRepository, card: Card) -> bool:
        both_found_nothing.wait()
        return add(self, card)

    def write() -> None:
        try:
            response = Client().put(
                _url(card_id),
                json.dumps({"body": "once", "publish_at": FUTURE}),
                content_type="application/json",
                headers=headers,
            )
            statuses.append(response.status_code)
        finally:
            connection.close()

    monkeypatch.setattr(DjangoCardRepository, "add", add_together)
    threads = [threading.Thread(target=write) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert sorted(statuses) == [200, 201]
    assert CardRow.objects.for_couple(CoupleId(couple.id)).get(id=card_id).version == 1
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
