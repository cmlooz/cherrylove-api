"""Media job handlers (ADR-013): registered at startup by MediaConfig.ready()."""

from __future__ import annotations

import uuid

from cherrylove.media import wiring
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.application.job_queue import Payload
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.django_job_queue import register_job


@register_job(VALIDATE_ASSET)
def validate_asset(payload: Payload) -> None:
    wiring.validate_asset().execute(
        CoupleId(uuid.UUID(str(payload["couple_id"]))), MediaId(uuid.UUID(str(payload["media_id"])))
    )
