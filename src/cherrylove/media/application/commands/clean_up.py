"""The four media clean-ups, scheduled by F8.4 (ADR-007 §1/§4, DEC-062, DEC-065, DEC-069, DEC-071).

One transaction per asset, locking it and checking again that it is still due. Running one again has no effect.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from cherrylove.media.application.audit import media_deleted, media_deletion_failed
from cherrylove.media.application.commands.delete_assets import DeleteAssets
from cherrylove.media.application.commands.delete_objects import enqueue_quarantine_deletion
from cherrylove.media.application.commands.validate_asset import enqueue_validation
from cherrylove.media.application.ports import DueMediaQuery, MediaAssetRepository, MediaStorageRepository
from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.job_queue import JobQueue
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.ids import CoupleId

logger = logging.getLogger("cherrylove.media")


@dataclass(frozen=True, slots=True)
class CleanUpResult:
    done: int
    failed: tuple[MediaId, ...]


@dataclass(frozen=True, slots=True)
class _Sweep:
    uow: UnitOfWork
    clock: Clock
    assets: MediaAssetRepository
    # None when a failure is only logged.
    failure_audit: AuditLog | None

    def run(
        self,
        listed: list[tuple[CoupleId, MediaId]],
        is_due: Callable[[MediaAsset, datetime], bool],
        apply: Callable[[MediaAsset, datetime], None],
    ) -> CleanUpResult:
        done = 0
        failed: list[MediaId] = []
        for couple_id, media_id in listed:
            # DEC-062: isolate one item of a batch job, so one broken asset does not hold back the others.
            try:
                with self.uow.atomic():
                    locked = self.assets.get_for_update(couple_id, media_id)
                    now = self.clock.now()
                    if locked is None or not is_due(locked, now):
                        continue
                    apply(locked, now)
                done += 1
            except Exception as error:
                failed.append(media_id)
                self._report(couple_id, media_id, type(error).__name__)
        return CleanUpResult(done, tuple(failed))

    def _report(self, couple_id: CoupleId, media_id: MediaId, error_type: str) -> None:
        """The type name only: a database error message can carry row values."""
        ids = {"media_id": str(media_id), "couple_id": str(couple_id)}
        logger.error("media clean-up failed", extra={**ids, "error": error_type})
        if self.failure_audit is None:
            return
        # DEC-062: audit a failed attempt after the rollback; a failing insert must not stop the batch.
        try:
            with self.uow.atomic():
                self.failure_audit.record(media_deletion_failed(couple_id, media_id, error_type))
        except Exception as error:
            logger.error("media clean-up failure not audited", extra={**ids, "error": type(error).__name__})


@dataclass(frozen=True, slots=True)
class ReleaseStaleReservations:
    """An upload never completed: the row goes, so the same ID can start again (DEC-065)."""

    uow: UnitOfWork
    clock: Clock
    due: DueMediaQuery
    assets: MediaAssetRepository
    quotas: MediaStorageRepository
    jobs: JobQueue
    audit: AuditLog

    def execute(self) -> CleanUpResult:
        sweep = _Sweep(self.uow, self.clock, self.assets, self.audit)
        return sweep.run(self.due.stale_reservations(self.clock.now()), MediaAsset.is_stale_reservation, self._release)

    def _release(self, asset: MediaAsset, now: datetime) -> None:
        # No sync change: a reservation that never completed was not synced.
        self.assets.remove(asset)
        quota = self.quotas.get_for_update(asset.couple_id)
        self.quotas.save(quota.release(asset.declared_size))
        enqueue_quarantine_deletion(self.jobs, asset, now=now)
        self.audit.record(media_deleted(asset, None, None))


@dataclass(frozen=True, slots=True)
class DeleteNeverAttached:
    """A ready file that no entity took in time (DEC-065)."""

    uow: UnitOfWork
    clock: Clock
    due: DueMediaQuery
    deletion: DeleteAssets

    def execute(self) -> CleanUpResult:
        sweep = _Sweep(self.uow, self.clock, self.deletion.assets, self.deletion.audit)
        return sweep.run(
            self.due.never_attached(self.clock.now()),
            MediaAsset.is_never_attached,
            lambda asset, now: self.deletion.execute([asset], actor=None, now=now),
        )


@dataclass(frozen=True, slots=True)
class RetryValidation:
    """A completed upload still pending: enqueue its validation again, once a day."""

    uow: UnitOfWork
    clock: Clock
    due: DueMediaQuery
    assets: MediaAssetRepository
    jobs: JobQueue

    def execute(self) -> CleanUpResult:
        sweep = _Sweep(self.uow, self.clock, self.assets, None)
        return sweep.run(
            self.due.validation_to_retry(self.clock.now()), MediaAsset.is_validation_retry_due, self._retry
        )

    def _retry(self, asset: MediaAsset, now: datetime) -> None:
        enqueue_validation(self.jobs, asset.couple_id, asset.id, retried_on=now.astimezone(UTC).date())


@dataclass(frozen=True, slots=True)
class GiveUpValidation:
    """A completed upload that never got validated."""

    uow: UnitOfWork
    clock: Clock
    due: DueMediaQuery
    deletion: DeleteAssets

    def execute(self) -> CleanUpResult:
        sweep = _Sweep(self.uow, self.clock, self.deletion.assets, self.deletion.audit)
        return sweep.run(
            self.due.validation_overdue(self.clock.now()),
            MediaAsset.is_validation_overdue,
            lambda asset, now: self.deletion.execute([asset], actor=None, now=now),
        )
