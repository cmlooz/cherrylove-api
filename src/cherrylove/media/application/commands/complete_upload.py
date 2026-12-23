"""Mark an upload finished and enqueue its validation (ADR-007 §3, ADR-013 §1, DEC-065)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.media.application.audit import recording_rejections
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.application.ports import MediaAssetRepository
from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.job_queue import JobQueue
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class CompleteUpload:
    uow: UnitOfWork
    clock: Clock
    assets: MediaAssetRepository
    jobs: JobQueue
    audit: AuditLog

    def execute(self, actor: Actor, raw_media_id: uuid.UUID) -> MediaAsset:
        media_id = MediaId(raw_media_id)
        with recording_rejections(self.audit, actor, raw_media_id, "media.upload_completed"), self.uow.atomic():
            locked = self.assets.get_for_update(actor.couple_id, media_id)
            if locked is None or locked.owner_id != actor.user_id:
                raise NotFound
            completed = locked.complete(now=self.clock.now())
            if completed is not locked:
                self.assets.save(completed)
                self.jobs.enqueue(
                    VALIDATE_ASSET,
                    {"couple_id": str(actor.couple_id), "media_id": str(media_id)},
                    idempotency_key=f"media.validate:{media_id}",
                    queue="media",
                )
            return completed
