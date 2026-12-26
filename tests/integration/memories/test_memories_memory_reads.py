"""The gallery over HTTP (REQ-F-MEM-01/07, REQ-N-PERF-02)."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row

pytestmark = pytest.mark.integration

MEMORIES = "/api/v1/memories"


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"g.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _views(couple: Couple) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM audit_event WHERE action = 'memory.viewed' AND couple_id = %s", [couple.id]
        )
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.req("REQ-F-MEM-01")
@pytest.mark.django_db(transaction=True)
def test_pages_hold_every_live_memory_of_both_partners_once_and_in_order(client: Client) -> None:
    couple, author, partner = _couple()
    other, stranger, _ = _couple()
    days = (date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 2), date(2026, 10, 2), date(2026, 10, 3))
    rows = [make_memory_row(couple, author if i % 2 else partner, memory_date=day) for i, day in enumerate(days)]
    make_memory_row(couple, author, deleted_at=CREATED_AT)
    make_memory_row(other, stranger)
    headers = _bearer(partner)

    found: list[str] = []
    query: dict[str, str] = {"limit": "2"}
    for _ in range(len(rows)):
        page = client.get(MEMORIES, query, headers=headers).json()
        found += [item["id"] for item in page["results"]]
        if page["next_cursor"] is None:
            break
        query["cursor"] = page["next_cursor"]

    expected = sorted(rows, key=lambda row: (row.memory_date, row.id), reverse=True)
    assert found == [str(row.id) for row in expected]
    assert _views(couple) == 0


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_the_list_costs_the_same_queries_for_one_memory_and_for_fifty(client: Client) -> None:
    couple, author, _ = _couple()
    make_memory_row(couple, author)
    headers = _bearer(author)  # issuing a token has its own queries
    assert client.get(MEMORIES, headers=headers).status_code == 200  # warms the cached actor
    with CaptureQueriesContext(connection) as one:
        assert len(client.get(MEMORIES, headers=headers).json()["results"]) == 1

    for _ in range(49):
        make_memory_row(couple, author)
    with CaptureQueriesContext(connection) as fifty:
        assert len(client.get(MEMORIES, headers=headers).json()["results"]) == 50

    assert len(fifty) == len(one)
