"""Audit of rejected attempts (ADR-008 §3): which errors are recorded, and with what reason."""

from __future__ import annotations

import uuid
from collections.abc import Collection

import pytest

from cherrylove.shared.application.rejections import recording_rejections
from cherrylove.shared.domain.actor import Membership
from cherrylove.shared.domain.errors import DomainError, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog

USER = UserId(uuid.uuid7())
ACTOR = InMemoryActorResolver(Membership(USER, CoupleId(uuid.uuid7()), "es")).resolve(USER)
ENTITY_ID = uuid.uuid7()


def _attempt(
    audit: InMemoryAuditLog,
    error: Exception | None,
    *,
    field_codes: Collection[str] = (),
    changed_action: str | None = None,
) -> None:
    with recording_rejections(
        audit,
        ACTOR,
        entity_type="card",
        entity_id=ENTITY_ID,
        action="card.created",
        errors=(NotAuthor,),
        field_codes=field_codes,
    ) as attempt:
        if changed_action is not None:
            attempt.action = changed_action
        if error is not None:
            raise error


@pytest.mark.req("REQ-F-LOG-02")
def test_a_listed_error_is_audited_with_its_code_and_raised_again() -> None:
    audit, error = InMemoryAuditLog(), NotAuthor()
    with pytest.raises(NotAuthor) as raised:
        _attempt(audit, error)
    assert raised.value is error
    [event] = audit.rejected
    assert (event.action, event.outcome, event.actor) == ("card.created", "rejected", ACTOR)
    assert (event.entity_type, event.entity_id) == ("card", ENTITY_ID)
    assert event.changes == {"reason": {"from": None, "to": "not_author"}}
    assert audit.events == []


@pytest.mark.req("REQ-F-LOG-02")
def test_a_listed_field_code_is_audited_as_the_reason() -> None:
    audit = InMemoryAuditLog()
    with pytest.raises(FieldError):
        _attempt(audit, FieldError("/body", "blank"), field_codes={"blank"})
    [event] = audit.rejected
    assert event.changes == {"reason": {"from": None, "to": "blank"}}


@pytest.mark.req("REQ-F-LOG-02")
@pytest.mark.parametrize("error", [FieldError("/body", "invalid_type"), NotFound()], ids=["field_code", "class"])
def test_an_error_that_is_not_listed_is_raised_and_not_audited(error: DomainError) -> None:
    audit = InMemoryAuditLog()
    with pytest.raises(type(error)):
        _attempt(audit, error, field_codes={"blank"})
    assert audit.rejected == []


@pytest.mark.req("REQ-F-LOG-02")
def test_the_action_changed_during_the_attempt_is_stored() -> None:
    audit = InMemoryAuditLog()
    with pytest.raises(NotAuthor):
        _attempt(audit, NotAuthor(), changed_action="card.updated")
    assert [event.action for event in audit.rejected] == ["card.updated"]


@pytest.mark.req("REQ-F-LOG-02")
def test_an_attempt_without_an_error_writes_nothing() -> None:
    audit = InMemoryAuditLog()
    _attempt(audit, None)
    assert audit.rejected == []
    assert audit.events == []
