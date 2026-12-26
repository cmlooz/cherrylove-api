"""Delete locked assets: the one path of `detach` and of the clean-ups (ADR-007 §1/§4, DEC-065, DEC-066).

Lock order: the caller holds the asset locks, then storage, then sync.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from cherrylove.media.application.audit import media_deleted
from cherrylove.media.application.commands.delete_objects import (
    enqueue_object_deletion,
    enqueue_quarantine_deletion,
)
from cherrylove.media.application.ports import MediaAssetRepository, MediaStorageRepository
from cherrylove.media.domain.asset import MediaAsset, MediaStatus
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.job_queue import JobQueue
from cherrylove.shared.domain.actor import Actor


@dataclass(frozen=True, slots=True)
class DeleteAssets:
    assets: MediaAssetRepository
    quotas: MediaStorageRepository
    changes: ChangeRecorder
    audit: AuditLog
    jobs: JobQueue

    def execute(self, locked: Sequence[MediaAsset], *, actor: Actor | None, now: datetime) -> None:
        """`locked`: assets of one couple, locked by the caller, none of them `deleted`."""
        deleted = [(before, before.delete(now=now)) for before in locked]
        for _, after in deleted:
            self.assets.save(after)
        self._give_back(locked)
        author_id = None if actor is None else actor.user_id
        for before, after in deleted:
            self.changes.record(before.couple_id, "media_asset", before.id.value, author_id)
            self.audit.record(media_deleted(before, after, actor))
            enqueue_object_deletion(self.jobs, before.couple_id, before.id, now=now)
            if before.status is MediaStatus.PENDING:
                enqueue_quarantine_deletion(self.jobs, before, now=now)

    def _give_back(self, locked: Sequence[MediaAsset]) -> None:
        """A rejected asset holds no quota, so the storage row is locked only when a counter changes."""
        counted = [asset for asset in locked if asset.status in (MediaStatus.READY, MediaStatus.PENDING)]
        if not counted:
            return
        quota = self.quotas.get_for_update(counted[0].couple_id)
        for asset in counted:
            if asset.status is MediaStatus.PENDING:
                quota = quota.release(asset.declared_size)
            elif asset.stored_bytes is not None:
                quota = quota.free(asset.stored_bytes)
        self.quotas.save(quota)
