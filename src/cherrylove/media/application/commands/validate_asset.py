"""Validate an uploaded file in the worker (ADR-007 §3, DEC-068).

The runner keeps one transaction open around the job, so storage I/O happens before any lock is taken.
Lock order: asset, then storage, then sync.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from cherrylove.media.application.audit import media_ready, media_rejected
from cherrylove.media.application.commands.delete_objects import (
    enqueue_object_deletion,
    enqueue_quarantine_deletion,
)
from cherrylove.media.application.ports import (
    FileInspector,
    MediaAssetRepository,
    MediaStorageRepository,
    ObjectStorage,
)
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant, quarantine_key, variant_key
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.application.job_queue import JobQueue
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.ids import CoupleId

VALIDATE_ASSET = "media.validate_asset"

# A stored object never changes (ADR-011 §3).
_CACHE_CONTROL = "private, max-age=31536000, immutable"


def enqueue_validation(
    jobs: JobQueue, couple_id: CoupleId, media_id: MediaId, *, retried_on: date | None = None
) -> None:
    """A retry carries its date: a key that already ran, or failed for good, never runs again (ADR-013 §2)."""
    key = f"media.validate:{media_id}"
    jobs.enqueue(
        VALIDATE_ASSET,
        {"couple_id": str(couple_id), "media_id": str(media_id)},
        idempotency_key=key if retried_on is None else f"{key}:{retried_on.isoformat()}",
        queue="media",
    )


@dataclass(frozen=True, slots=True)
class ValidateAsset:
    uow: UnitOfWork
    clock: Clock
    assets: MediaAssetRepository
    quotas: MediaStorageRepository
    storage: ObjectStorage
    changes: ChangeRecorder
    audit: AuditLog
    jobs: JobQueue
    inspectors: Mapping[MediaKind, FileInspector]

    def execute(self, couple_id: CoupleId, media_id: MediaId) -> None:
        asset = self.assets.get(couple_id, media_id)
        if asset is None or asset.status is not MediaStatus.PENDING:
            return
        # Holds the download and the derived files until they are uploaded.
        with TemporaryDirectory() as folder:
            source = Path(folder) / "upload"
            match self._inspect(asset, source):
                case RejectionCode() as code:
                    self._reject(couple_id, media_id, code)
                case derived:
                    stored_bytes = self._upload(asset, source, derived)
                    variants = tuple(variant for variant in Variant if variant in derived)
                    self._publish(couple_id, media_id, stored_bytes=stored_bytes, variants=variants)

    def _inspect(self, asset: MediaAsset, source: Path) -> Mapping[Variant, Path] | RejectionCode:
        """Download to `source` and inspect."""
        if not self.storage.download(quarantine_key(asset.couple_id, asset.id), source):
            return RejectionCode.OBJECT_MISSING
        if source.stat().st_size != asset.declared_size:
            return RejectionCode.SIZE_MISMATCH
        inspector = self.inspectors[asset.kind]
        return inspector.inspect(source, kind=asset.kind, content_type=asset.declared_content_type)

    def _upload(self, asset: MediaAsset, source: Path, derived: Mapping[Variant, Path]) -> int:
        """Store the original and its variants; return the bytes they take."""
        # The original comes from the checked local file, not from a copy of the quarantine object:
        # its presigned POST may still be valid, so the client could have replaced it.
        files = {Variant.ORIGINAL: (source, asset.declared_content_type)}
        files |= {variant: (path, "image/webp") for variant, path in derived.items()}
        for variant, (path, content_type) in files.items():
            key = variant_key(asset.couple_id, asset.id, variant)
            self.storage.upload(path, key, content_type=content_type, cache_control=_CACHE_CONTROL)
        return sum(path.stat().st_size for path, _ in files.values())

    def _publish(
        self, couple_id: CoupleId, media_id: MediaId, *, stored_bytes: int, variants: tuple[Variant, ...]
    ) -> None:
        with self.uow.atomic():
            locked = self.assets.get_for_update(couple_id, media_id)
            now = self.clock.now()
            if locked is None or locked.status is not MediaStatus.PENDING:
                # When it is ready, a parallel validation won and these are its objects.
                if locked is None or locked.status is not MediaStatus.READY:
                    enqueue_object_deletion(self.jobs, couple_id, media_id, now=now)
                return
            ready = locked.mark_ready(stored_bytes=stored_bytes, variants=variants, now=now)
            self.assets.save(ready)
            quota = self.quotas.get_for_update(couple_id)
            self.quotas.save(quota.settle(declared_size=ready.declared_size, stored_bytes=stored_bytes))
            self.changes.record(couple_id, "media_asset", media_id.value, None)
            self.audit.record(media_ready(locked, ready))
            enqueue_quarantine_deletion(self.jobs, locked, now=now)

    def _reject(self, couple_id: CoupleId, media_id: MediaId, code: RejectionCode) -> None:
        with self.uow.atomic():
            locked = self.assets.get_for_update(couple_id, media_id)
            if locked is None or locked.status is not MediaStatus.PENDING:
                return
            now = self.clock.now()
            rejected = locked.reject(code, now=now)
            self.assets.save(rejected)
            quota = self.quotas.get_for_update(couple_id)
            self.quotas.save(quota.release(rejected.declared_size))
            self.changes.record(couple_id, "media_asset", media_id.value, None)
            self.audit.record(media_rejected(locked, rejected))
            enqueue_quarantine_deletion(self.jobs, locked, now=now)
            # An earlier attempt may have stored some files before it failed, and no row lists them.
            enqueue_object_deletion(self.jobs, couple_id, media_id, now=now)
