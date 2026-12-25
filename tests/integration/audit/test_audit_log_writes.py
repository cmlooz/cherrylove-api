"""AuditLog on PostgreSQL: commits with the change, survives a rollback when rejected (F1.12, ADR-008 §3)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from django.db import connections
from django.test.utils import CaptureQueriesContext

from cherrylove.audit.infrastructure.postgres_audit_log import PostgresAuditLog, RejectedOutsideRollbackError
from cherrylove.shared.application.audit_log import AuditEvent
from cherrylove.shared.application.request_context import current_request_id
from cherrylove.shared.domain.actor import Membership
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.clock import SystemClock, Uuid7Generator
from cherrylove.shared.infrastructure.django_unit_of_work import DjangoUnitOfWork
from tests.fakes.actor import InMemoryActorResolver

pytestmark = pytest.mark.integration
DBS = ["default", "maintenance"]


class Rejected(Exception):
    pass


def _rows(sql: str, params: list[Any]) -> list[tuple[Any, ...]]:
    with connections["default"].cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


@pytest.fixture
def probe() -> Iterator[str]:
    name = f"audit_probe_{uuid.uuid4().hex[:8]}"
    with connections["maintenance"].cursor() as cursor:
        cursor.execute(f"CREATE TABLE {name} (id uuid PRIMARY KEY)")
    yield name
    with connections["maintenance"].cursor() as cursor:
        cursor.execute(f"DROP TABLE {name}")


def _events(entity_id: uuid.UUID) -> list[tuple[Any, ...]]:
    rows = _rows(
        "SELECT action, outcome, actor_type, request_id, changes FROM audit_event WHERE entity_id = %s",
        [entity_id],
    )
    # Django's psycopg backend returns jsonb as text from raw cursors (JSONField parses it).
    return [(*row[:4], json.loads(row[4])) for row in rows]


@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.django_db(databases=DBS, transaction=True)
def test_in_transaction_write_commits_with_the_change(probe: str) -> None:
    uow, audit, entity = DjangoUnitOfWork(), PostgresAuditLog(SystemClock(), Uuid7Generator()), uuid.uuid7()
    token = current_request_id.set("trace-audit")
    try:
        with uow.atomic():
            _rows(f"INSERT INTO {probe} (id) VALUES (%s) RETURNING id", [entity])
            audit.record(
                AuditEvent(
                    action="probe.created",
                    actor_type="system",
                    entity_type="probe",
                    entity_id=entity,
                    changes={"body": {"changed": True}},
                )
            )
    finally:
        current_request_id.reset(token)
    assert _rows(f"SELECT count(*) FROM {probe} WHERE id = %s", [entity]) == [(1,)]
    assert _events(entity) == [("probe.created", "success", "system", "trace-audit", {"body": {"changed": True}})]


@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.django_db(databases=DBS, transaction=True)
def test_rollback_removes_the_change_and_its_audit_and_the_rejection_survives(probe: str) -> None:
    uow, audit, entity = DjangoUnitOfWork(), PostgresAuditLog(SystemClock(), Uuid7Generator()), uuid.uuid7()
    event = AuditEvent(action="probe.created", actor_type="system", entity_type="probe", entity_id=entity)
    with pytest.raises(Rejected), uow.atomic():
        _rows(f"INSERT INTO {probe} (id) VALUES (%s) RETURNING id", [entity])
        audit.record(event)
        raise Rejected
    assert _rows(f"SELECT count(*) FROM {probe} WHERE id = %s", [entity]) == [(0,)]
    assert _events(entity) == []

    audit.record_rejected(
        AuditEvent(
            action="probe.created", outcome="rejected", actor_type="system", entity_type="probe", entity_id=entity
        )
    )
    assert [row[:2] for row in _events(entity)] == [("probe.created", "rejected")]


@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.django_db(databases=DBS, transaction=True)
def test_rejected_write_inside_an_open_transaction_is_refused() -> None:
    audit = PostgresAuditLog(SystemClock(), Uuid7Generator())
    with pytest.raises(RejectedOutsideRollbackError), DjangoUnitOfWork().atomic():
        audit.record_rejected(AuditEvent(action="probe.created", outcome="rejected", actor_type="system"))


@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.django_db(transaction=True)
def test_the_actor_couple_wins_and_the_event_couple_serves_events_without_actor() -> None:
    audit, ids = PostgresAuditLog(SystemClock(), Uuid7Generator()), Uuid7Generator()
    user, couple, other = UserId(ids.new()), CoupleId(ids.new()), CoupleId(ids.new())
    actor = InMemoryActorResolver(Membership(user, couple, "es")).resolve(user)
    by_actor, by_system = ids.new(), ids.new()
    audit.record(AuditEvent(action="probe.created", actor=actor, couple_id=other, entity_id=by_actor))
    audit.record(AuditEvent(action="probe.created", actor_type="system", couple_id=other, entity_id=by_system))
    sql = "SELECT couple_id FROM audit_event WHERE entity_id = %s"
    assert _rows(sql, [by_actor]) == [(couple.value,)]
    assert _rows(sql, [by_system]) == [(other.value,)]


@pytest.mark.req("ADR-008")
@pytest.mark.django_db(transaction=True)
def test_record_many_stores_the_same_columns_as_record() -> None:
    audit, ids = PostgresAuditLog(SystemClock(), Uuid7Generator()), Uuid7Generator()
    user, couple, entity = UserId(ids.new()), CoupleId(ids.new()), ids.new()
    event = AuditEvent(
        action="probe.created",
        actor=InMemoryActorResolver(Membership(user, couple, "es")).resolve(user),
        entity_type="probe",
        entity_id=entity,
        changes={"body": {"changed": True}},
        ip="203.0.113.7",
        device={"platform": "web"},
    )
    token = current_request_id.set("trace-many")
    try:
        with DjangoUnitOfWork().atomic():
            audit.record(event)
            audit.record_many([event])
    finally:
        current_request_id.reset(token)
    columns = (
        "request_id, actor_type, actor_id, couple_id, action, outcome, entity_type, entity_id, ip, device, changes"
    )
    single, many = _rows(f"SELECT {columns} FROM audit_event WHERE entity_id = %s ORDER BY id", [entity])
    assert single == many
    assert _rows("SELECT count(DISTINCT id) FROM audit_event WHERE entity_id = %s", [entity]) == [(2,)]


@pytest.mark.req("REQ-N-PERF-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("count", "statements"), [(0, 0), (500, 1), (501, 2)])
def test_record_many_writes_in_groups(count: int, statements: int) -> None:
    audit, entity = PostgresAuditLog(SystemClock(), Uuid7Generator()), uuid.uuid7()
    events = [AuditEvent(action="probe.created", actor_type="system", entity_id=entity) for _ in range(count)]
    with DjangoUnitOfWork().atomic(), CaptureQueriesContext(connections["default"]) as queries:
        audit.record_many(events)
    assert len(queries) == statements
    assert _rows("SELECT count(*) FROM audit_event WHERE entity_id = %s", [entity]) == [(count,)]


@pytest.mark.req("ADR-008")
@pytest.mark.django_db(transaction=True)
def test_record_many_rolls_back_with_the_transaction() -> None:
    audit, entity = PostgresAuditLog(SystemClock(), Uuid7Generator()), uuid.uuid7()
    event = AuditEvent(action="probe.created", actor_type="system", entity_id=entity)
    with pytest.raises(Rejected), DjangoUnitOfWork().atomic():
        audit.record_many([event, event])
        raise Rejected
    assert _events(entity) == []
