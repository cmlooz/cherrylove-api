"""Validate an uploaded file in the worker (ADR-007 §3, DEC-068).

The runner keeps one transaction open around the job, so storage I/O happens before any lock is taken.
Lock order: asset, then storage, then sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from cherrylove.media.application.audit import media_rejected
from cherrylove.media.application.ports import (
    MediaAssetRepository,
    MediaStorageRepository,
    ObjectMissing,
    ObjectStorage,
)
from cherrylove.media.domain.asset import MediaAsset, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, quarantine_key
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.ids import CoupleId

VALIDATE_ASSET = "media.validate_asset"


@dataclass(frozen=True, slots=True)
class ValidateAsset:
    uow: UnitOfWork
    clock: Clock
    assets: MediaAssetRepository
    quotas: MediaStorageRepository
    storage: ObjectStorage
    changes: ChangeRecorder
    audit: AuditLog

    def execute(self, couple_id: CoupleId, media_id: MediaId) -> None:
        asset = self.assets.get(couple_id, media_id)
        if asset is None or asset.status is not MediaStatus.PENDING:
            return
        code = self._inspect(asset)
        if code is not None:
            self._reject(couple_id, media_id, code)

    def _inspect(self, asset: MediaAsset) -> RejectionCode | None:
        """Why the file is refused; None when nothing is wrong with what can be checked so far."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "upload"
            try:
                self.storage.download(quarantine_key(asset.couple_id, asset.id), path)
            except ObjectMissing:
                return RejectionCode.OBJECT_MISSING
            if path.stat().st_size != asset.declared_size:
                return RejectionCode.SIZE_MISMATCH
            # The file inspectors of each kind read `path` from here.
            return None

    def _reject(self, couple_id: CoupleId, media_id: MediaId, code: RejectionCode) -> None:
        with self.uow.atomic():
            locked = self.assets.get_for_update(couple_id, media_id)
            if locked is None or locked.status is not MediaStatus.PENDING:
                return
            rejected = locked.reject(code, now=self.clock.now())
            self.assets.save(rejected)
            quota = self.quotas.get_for_update(couple_id)
            self.quotas.save(quota.release(rejected.declared_size))
            self.changes.record(couple_id, "media_asset", media_id.value, None)
            self.audit.record(media_rejected(locked, rejected))
            # Best effort, after commit: the quarantine key identifies this one asset.
            self.uow.on_commit(partial(self.storage.delete_prefix, quarantine_key(couple_id, media_id)))
