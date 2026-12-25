"""GET /api/v1/places and /places/{place_id} (REQ-F-PLACE-02/03, REQ-N-PERF-02)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import UserId
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_place_row

pytestmark = pytest.mark.integration

PLACES = "/api/v1/places"


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"q.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    return make_couple(author, partner), author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _get(client: Client, user: User, url: str, **query: str | int) -> Any:
    return client.get(url, query, headers=_bearer(user))


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("count", [1, 50])
def test_the_list_costs_two_queries_however_many_places(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries, count: int
) -> None:
    couple, author, _ = _couple()
    for _ in range(count):
        place = make_place_row(couple, author)
        make_memory_row(couple, author, place_id=place.id)
    headers = _bearer(author)  # issuing a token has its own queries
    assert client.get(PLACES, headers=headers).status_code == 200  # warms the cached actor

    with django_assert_num_queries(2):
        response = client.get(PLACES, headers=headers)

    assert [item["memory_count"] for item in response.json()["results"]] == [1] * count


@pytest.mark.req("REQ-F-PLACE-02")
@pytest.mark.django_db(transaction=True)
def test_pages_hold_the_live_places_of_both_partners_without_repeats(client: Client) -> None:
    couple, author, partner = _couple()
    other_couple, stranger, _ = _couple()
    places = [make_place_row(couple, user) for user in (author, partner, author, partner, author)]
    make_place_row(couple, author, deleted_at=CREATED_AT)
    make_place_row(other_couple, stranger)
    make_memory_row(couple, author, place_id=places[0].id)
    make_memory_row(couple, partner, place_id=places[0].id)
    make_memory_row(couple, partner, place_id=places[0].id, deleted_at=CREATED_AT)

    items: list[dict[str, Any]] = []
    query: dict[str, str | int] = {"limit": 2}
    pages = 0
    while True:
        page = _get(client, partner, PLACES, **query)
        assert page.status_code == 200
        items += page.json()["results"]
        pages += 1
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break
        query["cursor"] = cursor

    assert pages == 3
    assert [item["id"] for item in items] == sorted((str(place.id) for place in places), reverse=True)
    assert {item["id"]: item["memory_count"] for item in items}[str(places[0].id)] == 2
    assert all("memory_ids" not in item for item in items)


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_a_cursor_of_another_couple_is_rejected(client: Client) -> None:
    couple, author, _ = _couple()
    _, stranger, _ = _couple()
    for _ in range(2):
        make_place_row(couple, author)
    cursor = _get(client, author, PLACES, limit=1).json()["next_cursor"]

    for user, value in ((stranger, cursor), (author, "garbage")):
        response = _get(client, user, PLACES, cursor=value)
        assert response.status_code == 400
        assert response.json()["errors"] == [{"pointer": "/cursor", "code": "invalid_cursor"}]


@pytest.mark.req("REQ-F-PLACE-03")
@pytest.mark.django_db(transaction=True)
def test_the_detail_lists_the_live_memories_in_gallery_order(client: Client) -> None:
    couple, author, partner = _couple()
    place = make_place_row(couple, author)
    newest = make_memory_row(couple, partner, place_id=place.id, memory_date=date(2026, 11, 2))
    first = make_memory_row(couple, author, place_id=place.id, memory_date=date(2026, 11, 1))
    second = make_memory_row(couple, author, place_id=place.id, memory_date=date(2026, 11, 1))
    make_memory_row(couple, author, place_id=place.id, deleted_at=CREATED_AT)
    make_memory_row(couple, author)
    tied = sorted((first.id, second.id), reverse=True)

    body = _get(client, partner, f"{PLACES}/{place.id}").json()

    assert body["memory_ids"] == [str(memory_id) for memory_id in (newest.id, *tied)]
    assert body["memory_count"] == 3
    assert body["description"] is None
