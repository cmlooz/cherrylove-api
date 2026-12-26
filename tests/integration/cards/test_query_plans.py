"""The card reads use the DATA-001 indexes (IMPL-API-001 F3.8; DATA-001). The 1 M-row run stays in F6."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from django.db import connection, connections
from pytest_django import DjangoDbBlocker

from cherrylove.cards.domain.card import CardId
from cherrylove.cards.infrastructure.due_cards import DjangoDueCards
from cherrylove.cards.infrastructure.mappers import to_columns
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.cards.infrastructure.queries import DjangoCardReader
from cherrylove.shared.application.cipher import FieldLocation
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.integration.cards.factories import card_cipher, make_card, make_couple, make_user

pytestmark = pytest.mark.integration

PAST = datetime(2020, 1, 1, 12, tzinfo=UTC)
FUTURE = datetime(2100, 1, 1, 12, tzinfo=UTC)
NOW = datetime(2050, 1, 1, 12, tzinfo=UTC)


@pytest.fixture(scope="module", autouse=True)
def _app_role_may_analyze(django_db_setup: None, django_db_blocker: DjangoDbBlocker) -> Iterator[None]:
    """The app role does not own the table, so PostgreSQL skips its ANALYZE with only a warning, and the plans
    would come from default estimates. The seed is never committed, so no other role can analyze it."""
    role = connections["default"].settings_dict["USER"]

    def run(statement: str) -> None:
        with django_db_blocker.unblock(), connections["maintenance"].cursor() as cursor:
            cursor.execute(statement)

    run(f"GRANT MAINTAIN ON cards_card TO {role}")
    yield
    run(f"REVOKE MAINTAIN ON cards_card FROM {role}")


class _NoDecryption:
    """The seeded rows share one ciphertext, which only decrypts for the row it was made for."""

    def encrypt(self, couple_id: CoupleId, where: FieldLocation, plaintext: str) -> bytes:
        raise NotImplementedError

    def decrypt(self, couple_id: CoupleId, where: FieldLocation, blob: bytes) -> str:
        return ""


@dataclass(frozen=True)
class _Seed:
    couple_id: CoupleId
    author_id: UserId


def _seed() -> _Seed:
    couples = []
    for name in ("first", "second"):
        users = (make_user(f"{name}-a@example.com"), make_user(f"{name}-b@example.com"))
        couples.append((make_couple(*users), users))
    couple, (author, _) = couples[0]
    template = make_card(couple, author, publish_at=FUTURE)
    columns = cast("dict[str, Any]", to_columns(template, card_cipher()))

    rows = []
    for owner, users in couples:
        for number in range(100):
            # Mostly published, plus some scheduled, due and deleted ones.
            state = number % 10
            publish_at = (FUTURE if state == 0 else PAST) + timedelta(days=number)
            changes = {
                "id": uuid.uuid7(),
                "couple_id": owner.id,
                "author_id": users[number % 2].id,
                "publish_at": publish_at,
                "published_at": None if state in (0, 1) else publish_at,
                "deleted_at": publish_at if state == 2 else None,
            }
            rows.append(CardRow(**{**columns, **changes}))
    CardRow.unscoped.bulk_create(rows)
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE cards_card")
        cursor.execute("SELECT reltuples FROM pg_class WHERE oid = 'cards_card'::regclass")
        analyzed = cursor.fetchone()
    # A skipped ANALYZE leaves -1 here and only warns: the plans would silently use default estimates.
    assert analyzed is not None
    assert analyzed[0] >= len(rows)
    return _Seed(CoupleId(couple.id), UserId(author.id))


def _today(seed: _Seed) -> None:
    # get_published is left out: it fetches the drawn cards by id, which is the primary key's job.
    reader = DjangoCardReader(_NoDecryption())
    start = PAST + timedelta(days=50)
    reader.ids_published_between(seed.couple_id, start, start + timedelta(days=1))
    reader.count_published_before(seed.couple_id, start)
    reader.id_published_before(seed.couple_id, start, 0)


def _mine(seed: _Seed) -> None:
    reader = DjangoCardReader(_NoDecryption())
    reader.list_by_author(seed.couple_id, seed.author_id, None, 21)
    after = (PAST + timedelta(days=50), CardId(uuid.uuid7()))
    reader.list_by_author(seed.couple_id, seed.author_id, after, 21)


def _due(seed: _Seed) -> None:
    DjangoDueCards().list_due(NOW)


def _card_queries(read: Callable[[], None]) -> list[tuple[str, Any]]:
    """The SQL and params the read really sends for cards_card, kept apart so nothing is interpolated."""
    captured: list[tuple[str, Any]] = []

    def record(execute: Callable[..., Any], sql: str, params: Any, many: bool, context: dict[str, Any]) -> Any:
        if '"cards_card"' in sql:
            captured.append((sql, params))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record):
        read()
    return captured


def _explain(sql: str, params: Any) -> dict[str, Any]:
    with connection.cursor() as cursor:
        # The test table is tiny, so a sequential scan would win on cost alone.
        cursor.execute("SET LOCAL enable_seqscan = off")
        cursor.execute(f"EXPLAIN (FORMAT JSON) {sql}", params)
        row = cursor.fetchone()
    assert row is not None
    document = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    return cast("dict[str, Any]", document[0]["Plan"])


def _nodes(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


@pytest.mark.req("REQ-N-PERF-03")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("read", "query_count", "index"),
    [
        (_today, 3, "cards_card_couple_pub_idx"),
        (_mine, 2, "cards_card_couple_author_idx"),
        (_due, 1, "cards_card_publish_due_idx"),
    ],
    ids=["today", "mine", "due"],
)
def test_a_card_read_uses_its_index(read: Callable[[_Seed], None], query_count: int, index: str) -> None:
    seed = _seed()

    queries = _card_queries(lambda: read(seed))

    assert len(queries) == query_count
    for sql, params in queries:
        nodes = list(_nodes(_explain(sql, params)))
        assert index in {node.get("Index Name") for node in nodes}, sql
        assert not [n for n in nodes if n["Node Type"] == "Seq Scan" and n.get("Relation Name") == "cards_card"], sql
