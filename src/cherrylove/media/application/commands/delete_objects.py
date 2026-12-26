"""Delete stored objects in the worker, and the helpers that enqueue it (ADR-007 §3, ADR-013 §1, DEC-065).

Each job reads the asset again when it runs: the same ID may have started a new upload in the meantime.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from cherrylove.media.application.commands.create_upload import UPLOAD_TTL
from cherrylove.media.application.ports import MediaAssetRepository, ObjectStorage
from cherrylove.media.domain.asset import MediaAsset, MediaStatus
from cherrylove.media.domain.keys import MediaId, asset_prefix, quarantine_key
from cherrylove.shared.application.job_queue import JobQueue, Payload
from cherrylove.shared.domain.ids import CoupleId

DELETE_QUARANTINE = "media.delete_quarantine"
DELETE_OBJECTS = "media.delete_objects"

# By then every presigned POST is dead, so nothing can write the key again: none is issued after `complete`.
QUARANTINE_DELAY = UPLOAD_TTL + timedelta(minutes=5)


def _payload(couple_id: CoupleId, media_id: MediaId) -> Payload:
    return {"couple_id": str(couple_id), "media_id": str(media_id)}


# The idempotency keys carry a time: a key that already ran never runs again, and one ID can need a second deletion.


def enqueue_quarantine_deletion(jobs: JobQueue, asset: MediaAsset, *, now: datetime) -> None:
    """`asset` as it was before the status change that makes the upload useless."""
    jobs.enqueue(
        DELETE_QUARANTINE,
        _payload(asset.couple_id, asset.id),
        idempotency_key=f"{DELETE_QUARANTINE}:{asset.id}:{asset.updated_at.isoformat()}",
        queue="media",
        run_after=now + QUARANTINE_DELAY,
    )


def enqueue_object_deletion(jobs: JobQueue, couple_id: CoupleId, media_id: MediaId, *, now: datetime) -> None:
    jobs.enqueue(
        DELETE_OBJECTS,
        _payload(couple_id, media_id),
        idempotency_key=f"{DELETE_OBJECTS}:{media_id}:{now.isoformat()}",
        queue="media",
    )


@dataclass(frozen=True, slots=True)
class DeleteQuarantine:
    assets: MediaAssetRepository
    storage: ObjectStorage

    def execute(self, couple_id: CoupleId, media_id: MediaId) -> None:
        asset = self.assets.get(couple_id, media_id)
        if asset is None or asset.status is not MediaStatus.PENDING:
            self.storage.delete_prefix(quarantine_key(couple_id, media_id))


@dataclass(frozen=True, slots=True)
class DeleteObjects:
    assets: MediaAssetRepository
    storage: ObjectStorage

    def execute(self, couple_id: CoupleId, media_id: MediaId) -> None:
        asset = self.assets.get(couple_id, media_id)
        if asset is None or asset.status in (MediaStatus.DELETED, MediaStatus.REJECTED):
            self.storage.delete_prefix(asset_prefix(couple_id, media_id))
