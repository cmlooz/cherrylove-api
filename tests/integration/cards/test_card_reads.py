"""GET cards/mine, cards/{card_id} and cards/pending-count (IMPL-API-001 F3.6; REQ-F-CARD-05/06, ADR-005 §4,
DEC-007/054/058)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import UserId
from tests.integration.cards.factories import PUBLISH_AT, make_card, make_couple, make_user

pytestmark = pytest.mark.integration

MINE = "/api/v1/cards/mine"
PENDING = "/api/v1/cards/pending-count"


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"r.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    return make_couple(author, partner), author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _get(client: Client, user: User, url: str, **query: str | int) -> Any:
    return client.get(url, query, headers=_bearer(user))


def _ids(page: Any) -> list[str]:
    return [card["id"] for card in page.json()["results"]]


def _views(card_id: uuid.UUID) -> list[uuid.UUID]:
    """The actors of the card's `card.viewed` events."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT actor_id FROM audit_event WHERE entity_id = %s AND action = 'card.viewed' ORDER BY id", [card_id]
        )
        return [actor_id for (actor_id,) in cursor.fetchall()]


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("count", [1, 50])
def test_my_cards_cost_one_query_however_many(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries, count: int
) -> None:
    couple, author, _ = _couple()
    for _ in range(count):
        make_card(couple, author)
    headers = _bearer(author)  # issuing a token has its own queries
    assert client.get(MINE, headers=headers).status_code == 200  # warms the cached actor and data key

    with django_assert_num_queries(1):
        response = client.get(MINE, headers=headers)

    assert len(_ids(response)) == count
    assert _views(uuid.UUID(_ids(response)[0])) == []


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
def test_my_cards_go_newest_first_across_pages_with_shared_dates(client: Client) -> None:
    couple, author, partner = _couple()
    later = make_card(couple, author, publish_at=PUBLISH_AT + timedelta(days=1))
    tied = [make_card(couple, author) for _ in range(4)]
    published = make_card(
        couple, author, publish_at=PUBLISH_AT - timedelta(days=1), published_at=PUBLISH_AT - timedelta(days=1)
    )
    make_card(couple, author, deleted_at=PUBLISH_AT)
    make_card(couple, partner)
    make_card(couple, partner, published_at=PUBLISH_AT)
    ordered = [later, *sorted(tied, key=lambda card: card.id.value, reverse=True), published]

    seen: list[str] = []
    query: dict[str, str | int] = {"limit": 2}
    pages = 0
    while True:
        page = _get(client, author, MINE, **query)
        assert page.status_code == 200
        seen += _ids(page)
        pages += 1
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break
        query["cursor"] = cursor

    assert pages == 3
    assert seen == [str(card.id) for card in ordered]
    assert _ids(_get(client, author, MINE)) == seen


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_a_foreign_or_broken_cursor_is_rejected(client: Client) -> None:
    couple, author, partner = _couple()
    for _ in range(2):
        make_card(couple, author)
    cursor = _get(client, author, MINE, limit=1).json()["next_cursor"]

    for user, value in ((partner, cursor), (author, "garbage")):
        response = _get(client, user, MINE, cursor=value)
        assert response.status_code == 400
        assert response.json()["errors"] == [{"pointer": "/cursor", "code": "invalid_cursor"}]


@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.django_db(transaction=True)
def test_i_open_my_cards_and_my_partners_published_ones(client: Client) -> None:
    couple, author, partner = _couple()
    scheduled = make_card(couple, author)
    published = make_card(couple, author, body="hello", published_at=PUBLISH_AT)

    for user, card in ((author, scheduled), (author, published), (partner, published)):
        response = _get(client, user, f"/api/v1/cards/{card.id}")
        assert (response.status_code, response.json()["id"], response.json()["body"]) == (200, str(card.id), card.body)

    assert _views(scheduled.id.value) == [author.id]
    assert _views(published.id.value) == [author.id, partner.id]


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_every_card_i_may_not_open_is_the_same_not_found(client: Client) -> None:
    couple, author, partner = _couple()
    other_couple, stranger, _ = _couple()
    hidden = [
        (partner, make_card(couple, author).id.value),
        (author, make_card(couple, author, deleted_at=PUBLISH_AT).id.value),
        (partner, make_card(couple, author, deleted_at=PUBLISH_AT).id.value),
        (author, make_card(other_couple, stranger, published_at=PUBLISH_AT).id.value),
        (author, uuid.uuid7()),
        (author, uuid.uuid4()),
    ]

    answers = []
    per_request = {"instance", "request_id"}
    for user, card_id in hidden:
        response = _get(client, user, f"/api/v1/cards/{card_id}")
        assert (response.status_code, response.json()["code"]) == (404, "not_found")
        answers.append({key: value for key, value in response.json().items() if key not in per_request})
        assert _views(card_id) == []

    assert all(answer == answers[0] for answer in answers)


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.django_db(transaction=True)
def test_the_pending_count_is_the_partners_unpublished_cards_and_nothing_else(client: Client) -> None:
    couple, author, partner = _couple()
    due = datetime.now(UTC) - timedelta(minutes=5)
    make_card(couple, author)
    make_card(couple, author, publish_at=due)  # due, not yet published by the job
    make_card(couple, author, published_at=PUBLISH_AT)
    make_card(couple, author, deleted_at=PUBLISH_AT)
    make_card(couple, partner)

    response = _get(client, partner, PENDING)

    assert (response.status_code, response.json()) == (200, {"count": 2})
    assert _get(client, author, PENDING).json() == {"count": 1}


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_reads_need_a_token(client: Client) -> None:
    for url in (MINE, PENDING, f"/api/v1/cards/{uuid.uuid7()}"):
        assert client.get(url).status_code == 401
