"""Media audit events (ADR-008 §2-3): an asset is metadata only; presigned fields are never recorded."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.errors import FileTooLarge, MediaIdTaken, MediaRejected, QuotaExceeded
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.application.audit_log import AuditEvent, AuditLog, classify, diff
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import FieldError, NotFound
from cherrylove.shared.domain.ids import CoupleId

MEDIA_FIELDS = classify(
    "media_asset",
    MediaAsset,
    loggable={
        "id",
        "couple_id",
        "owner_id",
        "kind",
        "status",
        "declared_content_type",
        "declared_size",
        "stored_bytes",
        "variants",
        "rejection_code",
        "created_at",
        "updated_at",
        "completed_at",
        "ready_at",
        "attached_at",
    },
    content=set(),
)

REJECTIONS = (FileTooLarge, QuotaExceeded, NotFound, MediaRejected, MediaIdTaken)


def _snapshot(asset: MediaAsset) -> dict[str, object]:
    return {field.name: getattr(asset, field.name) for field in dataclasses.fields(asset)}


def upload_started(actor: Actor, asset: MediaAsset) -> AuditEvent:
    return AuditEvent(
        action="media.upload_started",
        actor=actor,
        entity_type="media_asset",
        entity_id=asset.id.value,
        changes=diff(MEDIA_FIELDS, None, _snapshot(asset)),
    )


def _validated(action: str, before: MediaAsset, after: MediaAsset) -> AuditEvent:
    """A change made by the validation job, so there is no actor."""
    return AuditEvent(
        action=action,
        actor_type="system",
        couple_id=after.couple_id,
        entity_type="media_asset",
        entity_id=after.id.value,
        changes=diff(MEDIA_FIELDS, _snapshot(before), _snapshot(after)),
    )


def media_rejected(before: MediaAsset, after: MediaAsset) -> AuditEvent:
    """`media.rejected`: the validation job refused the file (DEC-068)."""
    return _validated("media.rejected", before, after)


def media_ready(before: MediaAsset, after: MediaAsset) -> AuditEvent:
    return _validated("media.ready", before, after)


def media_deleted(before: MediaAsset, after: MediaAsset | None, actor: Actor | None) -> AuditEvent:
    """`media.deleted`, by a partner or, without an actor, by a clean-up; `after` is None when the row is removed."""
    return AuditEvent(
        action="media.deleted",
        actor=actor,
        actor_type="system" if actor is None else None,
        couple_id=before.couple_id,
        entity_type="media_asset",
        entity_id=before.id.value,
        changes=diff(MEDIA_FIELDS, _snapshot(before), {} if after is None else _snapshot(after)),
    )


def media_deletion_failed(couple_id: CoupleId, media_id: MediaId, error_type: str) -> AuditEvent:
    """A clean-up could not delete this asset. The error type only: a message can carry row values."""
    return AuditEvent(
        action="media.deleted",
        outcome="failed",
        actor_type="system",
        couple_id=couple_id,
        entity_type="media_asset",
        entity_id=media_id.value,
        changes={"reason": {"from": None, "to": error_type}},
    )


@contextmanager
def recording_rejections(audit: AuditLog, actor: Actor, media_id: uuid.UUID, action: str) -> Iterator[None]:
    """Audit a rejected attempt. Enter it before `uow.atomic()`, so it writes after the rollback."""
    try:
        yield
    except REJECTIONS as error:
        reason = error.field_code if isinstance(error, FieldError) else error.code
        audit.record_rejected(
            AuditEvent(
                action=action,
                outcome="rejected",
                actor=actor,
                entity_type="media_asset",
                entity_id=media_id,
                changes={"reason": {"from": None, "to": reason}},
            )
        )
        raise
