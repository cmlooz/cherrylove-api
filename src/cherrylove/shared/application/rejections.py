"""Audit of rejected attempts, shared by the modules (ADR-001 §3, ADR-008 §3)."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager

from cherrylove.shared.application.audit_log import AuditEvent, AuditLog
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import DomainError, FieldError


@dataclasses.dataclass(slots=True)
class Attempt:
    action: str


@contextmanager
def recording_rejections(  # noqa: PLR0913 - keyword-only, one per part of the audit event
    audit: AuditLog,
    actor: Actor,
    *,
    entity_type: str,
    entity_id: uuid.UUID,
    action: str,
    errors: tuple[type[DomainError], ...],
    field_codes: Collection[str] = (),
) -> Iterator[Attempt]:
    """Audit a rejected attempt. Enter it before `uow.atomic()`, so it writes after the rollback."""
    attempt = Attempt(action)
    try:
        yield attempt
    except DomainError as error:
        # Format errors are never audited: a FieldError counts only with a listed field code.
        if isinstance(error, errors) or (isinstance(error, FieldError) and error.field_code in field_codes):
            reason = error.field_code if isinstance(error, FieldError) else error.code
            audit.record_rejected(
                AuditEvent(
                    action=attempt.action,
                    outcome="rejected",
                    actor=actor,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    changes={"reason": {"from": None, "to": reason}},
                )
            )
        raise
