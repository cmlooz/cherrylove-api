"""Card rows of the permission matrix (IMPL-API-001 F3.7; ADR-005 §7), one test per row. Each of read, edit and
delete is checked for the author and the partner on a scheduled, a published and a deleted card, with the checks
in a fixed order: not visible 404, not the author 403, own deleted 410, own published 409, otherwise allowed.
Deleting an own deleted card again is the exception: 204 with no effect (DEC-057).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from django.test import Client

from cherrylove.cards.domain.card import Card
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.cross_couple import FACTORIES, api_routes
from tests.integration.cards.factories import make_card, make_couple, make_user

pytestmark = pytest.mark.integration

FUTURE = "2100-01-01T12:00:00Z"
FUTURE_AT = datetime(2100, 1, 1, 12, tzinfo=UTC)
PAST_AT = datetime(2020, 1, 1, 12, tzinfo=UTC)


def _couple_with_card(state: str) -> tuple[Card, User, User]:
    author, partner = (make_user(f"m.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    card = make_card(
        couple,
        author,
        publish_at=PAST_AT if state == "published" else FUTURE_AT,
        published_at=PAST_AT if state == "published" else None,
        deleted_at=PAST_AT if state == "deleted" else None,
    )
    return card, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _url(card_id: uuid.UUID) -> str:
    return f"/api/v1/cards/{card_id}"


def _read(client: Client, user: User, card_id: uuid.UUID) -> Any:
    return client.get(_url(card_id), headers=_bearer(user))


def _edit(client: Client, user: User, card_id: uuid.UUID) -> Any:
    # A changed body: a write that changes nothing is accepted even on a published card (DEC-059).
    payload = {"body": "changed", "publish_at": FUTURE}
    return client.put(_url(card_id), payload, content_type="application/json", headers=_bearer(user))


def _delete(client: Client, user: User, card_id: uuid.UUID) -> Any:
    return client.delete(_url(card_id), headers=_bearer(user))


def _state_of(card: Card) -> tuple[int, datetime | None, datetime | None]:
    row = CardRow.objects.for_couple(card.couple_id).get(id=card.id.value)
    return row.version, row.published_at, row.deleted_at


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled", "published"])
def test_row_read_author_allowed(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    assert _read(client, author, card.id.value).status_code == 200


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["published"])
def test_row_read_partner_allowed(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    assert _read(client, partner, card.id.value).status_code == 200


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["deleted"])
def test_row_read_author_not_found(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    assert _read(client, author, card.id.value).status_code == 404


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled", "deleted"])
def test_row_read_partner_not_found(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    assert _read(client, partner, card.id.value).status_code == 404
    assert _read(client, partner, uuid.uuid7()).status_code == 404


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled"])
def test_row_edit_author_allowed(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    assert _edit(client, author, card.id.value).status_code == 200


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["published"])
def test_row_edit_author_conflict(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    before = _state_of(card)
    response = _edit(client, author, card.id.value)
    assert (response.status_code, response.json()["code"]) == (409, "card_already_published")
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["deleted"])
def test_row_edit_author_gone(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    before = _state_of(card)
    response = _edit(client, author, card.id.value)
    assert (response.status_code, response.json()["code"]) == (410, "entity_deleted")
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["published"])
def test_row_edit_partner_forbidden(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    before = _state_of(card)
    response = _edit(client, partner, card.id.value)
    assert (response.status_code, response.json()["code"]) == (403, "not_author")
    assert _state_of(card) == before


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled", "deleted"])
def test_row_edit_partner_not_found(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    before = _state_of(card)
    assert _edit(client, partner, card.id.value).status_code == 404
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled"])
def test_row_delete_author_allowed(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    assert _delete(client, author, card.id.value).status_code == 204


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["published"])
def test_row_delete_author_conflict(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    before = _state_of(card)
    response = _delete(client, author, card.id.value)
    assert (response.status_code, response.json()["code"]) == (409, "card_already_published")
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["deleted"])
def test_row_delete_author_repeated_has_no_effect(client: Client, state: str) -> None:
    card, author, _ = _couple_with_card(state)
    before = _state_of(card)
    assert _delete(client, author, card.id.value).status_code == 204
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["published"])
def test_row_delete_partner_forbidden(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    before = _state_of(card)
    response = _delete(client, partner, card.id.value)
    assert (response.status_code, response.json()["code"]) == (403, "not_author")
    assert _state_of(card) == before


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["scheduled", "deleted"])
def test_row_delete_partner_not_found(client: Client, state: str) -> None:
    card, _, partner = _couple_with_card(state)
    before = _state_of(card)
    assert _delete(client, partner, card.id.value).status_code == 404
    assert _delete(client, partner, uuid.uuid7()).status_code == 404
    assert _state_of(card) == before


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
def test_row_create_partner_allowed(client: Client) -> None:
    _, _, partner = _couple_with_card("scheduled")
    assert _edit(client, partner, uuid.uuid7()).status_code == 201


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_read_create_delete_staff_denied(client: Client) -> None:
    card, _, _ = _couple_with_card("scheduled")
    staff = make_user(f"s.{uuid.uuid4().hex[:8]}@example.com")
    User.objects.filter(id=staff.id).update(is_staff=True)
    before = _state_of(card)
    new_id = uuid.uuid7()

    assert _read(client, staff, card.id.value).status_code == 401
    assert _edit(client, staff, new_id).status_code == 401
    assert _delete(client, staff, card.id.value).status_code == 401
    assert _state_of(card) == before
    assert not CardRow.objects.for_couple(card.couple_id).filter(id=new_id).exists()


@pytest.mark.req("REQ-N-SEC-02")
def test_row_cross_couple_harness_sends_every_card_method() -> None:
    assert any(route.name == "cards_card" and route.parameters == ("card_id",) for route in api_routes())
    assert set(FACTORIES["cards_card"].methods) == {"GET", "PUT", "DELETE"}
