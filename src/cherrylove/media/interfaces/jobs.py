"""Media job handlers (ADR-013): registered at startup by MediaConfig.ready()."""

from __future__ import annotations

import uuid

from cherrylove.media import wiring
from cherrylove.media.application.commands.delete_objects import DELETE_OBJECTS, DELETE_QUARANTINE
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.application.job_queue import Payload
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.django_job_queue import register_job


def _ids(payload: Payload) -> tuple[CoupleId, MediaId]:
    return CoupleId(uuid.UUID(str(payload["couple_id"]))), MediaId(uuid.UUID(str(payload["media_id"])))


@register_job(VALIDATE_ASSET)
def validate_asset(payload: Payload) -> None:
    wiring.validate_asset().execute(*_ids(payload))


@register_job(DELETE_QUARANTINE)
def delete_quarantine(payload: Payload) -> None:
    wiring.delete_quarantine().execute(*_ids(payload))


@register_job(DELETE_OBJECTS)
def delete_objects(payload: Payload) -> None:
    wiring.delete_objects().execute(*_ids(payload))
