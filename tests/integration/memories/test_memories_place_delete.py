"""DELETE /api/v1/places/{place_id} unlinks the memories (REQ-F-PLACE-05, ADR-009 §4)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_place_row

pytestmark = pytest.mark.integration


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"d.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _row(couple: Couple, memory_id: uuid.UUID) -> tuple[Any, ...]:
    rows = MemoryRow.objects.for_couple(CoupleId(couple.id)).values_list("place_id", "version", "updated_at")
    return tuple(rows.get(id=memory_id))


def _memory_events(couple: Couple) -> list[tuple[str, uuid.UUID, uuid.UUID, dict[str, Any]]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, entity_id, actor_id, changes::text FROM audit_event "
            "WHERE couple_id = %s AND entity_type = 'memory' ORDER BY entity_id",
            [couple.id],
        )
        return [(action, entity, actor, json.loads(changes)) for action, entity, actor, changes in cursor.fetchall()]


@pytest.mark.req("REQ-F-PLACE-05")
@pytest.mark.django_db(transaction=True)
def test_delete_unlinks_the_memories_of_both_partners_and_nothing_else(client: Client) -> None:
    couple, author, partner = _couple()
    place = make_place_row(couple, author)
    elsewhere = make_place_row(couple, author)
    mine = make_memory_row(couple, author, place_id=place.id)
    theirs = make_memory_row(couple, partner, place_id=place.id, version=3)
    other_place = make_memory_row(couple, partner, place_id=elsewhere.id)
    deleted = make_memory_row(couple, author, place_id=place.id, deleted_at=CREATED_AT)
    headers = _bearer(author)

    assert client.delete(f"/api/v1/places/{place.id}", headers=headers).status_code == 204

    for memory, version in ((mine, 2), (theirs, 4)):
        place_id, stored, updated_at = _row(couple, memory.id)
        assert (place_id, stored) == (None, version)
        assert updated_at != CREATED_AT
    assert _row(couple, other_place.id) == (elsewhere.id, 1, CREATED_AT)
    assert _row(couple, deleted.id) == (place.id, 1, CREATED_AT)

    index = SyncEntityIndex.objects.filter(couple_id=couple.id).order_by("seq")
    assert [(row.entity_type, row.entity_id, row.author_id) for row in index] == [
        ("memory", mine.id, author.id),
        ("memory", theirs.id, partner.id),
        ("place", place.id, author.id),
    ]
    assert _memory_events(couple) == [
        (
            "memory.updated",
            memory.id,
            author.id,
            {"place_id": {"from": str(place.id), "to": None}, "version": {"from": v, "to": v + 1}},
        )
        for memory, v in ((mine, 1), (theirs, 3))
    ]

    assert client.delete(f"/api/v1/places/{place.id}", headers=headers).status_code == 204
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 3
    assert len(_memory_events(couple)) == 2
    assert _row(couple, mine.id)[1] == 2


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("memories", "expected"), [(10, 9), (500, 10)])
def test_delete_costs_a_fixed_number_of_statements(client: Client, memories: int, expected: int) -> None:
    couple, author, _ = _couple()
    place = make_place_row(couple, author)
    for _ in range(memories):
        make_memory_row(couple, author, place_id=place.id)
    headers = _bearer(author)
    assert client.get("/api/v1/places", headers=headers).status_code == 200  # warms the cached actor

    with CaptureQueriesContext(connection) as queries:
        response = client.delete(f"/api/v1/places/{place.id}", headers=headers)

    assert response.status_code == 204
    statements = [query["sql"] for query in queries.captured_queries if query["sql"] not in ("BEGIN", "COMMIT")]
    # Place lock and update, memory lock and update, 2 + 2 for the changes, one audit insert per 500 events.
    assert len(statements) == expected
