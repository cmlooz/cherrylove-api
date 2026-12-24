"""The four media clean-ups (IMPL-API-001 F4.8; REQ-F-MEM-09/10, ADR-007 §1/§4, DEC-062, DEC-065)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from operator import attrgetter

import pytest

from cherrylove.media.application.commands.clean_up import (
    CleanUpResult,
    DeleteNeverAttached,
    GiveUpValidation,
    ReleaseStaleReservations,
    RetryValidation,
)
from cherrylove.media.application.commands.delete_assets import DeleteAssets
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.application.audit_log import AuditEvent
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder, RecordedChange
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.job_queue import EnqueuedJob, InMemoryJobQueue
from tests.fakes.media_repositories import InMemoryMediaAssetRepository, InMemoryMediaStorageRepository
from tests.fakes.unit_of_work import InMemoryUnitOfWork

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
HOUR, DAY, SECOND = timedelta(hours=1), timedelta(days=1), timedelta(seconds=1)
WEEK = 7 * DAY

type CleanUp = ReleaseStaleReservations | DeleteNeverAttached | RetryValidation | GiveUpValidation


def _pending(tail: int = 100) -> MediaAsset:
    return MediaAsset.start(
        id=MediaId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=COUPLE,
        owner_id=UserId(uuid7_at(DEFAULT_NOW, 2)),
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=80,
        now=DEFAULT_NOW - 30 * DAY,
    )


def _reservation(age: timedelta, tail: int = 100) -> MediaAsset:
    return replace(_pending(tail), updated_at=DEFAULT_NOW - age)


def _unattached(age: timedelta, tail: int = 100) -> MediaAsset:
    ready = _pending(tail).mark_ready(stored_bytes=70, variants=(), now=DEFAULT_NOW - age)
    return replace(ready, completed_at=DEFAULT_NOW - age)


def _completed(age: timedelta, tail: int = 100) -> MediaAsset:
    return replace(_pending(tail), completed_at=DEFAULT_NOW - age, attached_at=DEFAULT_NOW - age)


@dataclass
class ListedMedia:
    """What was listed, whatever the assets look like now."""

    ids: list[MediaId]

    def _list(self, now: datetime) -> list[tuple[CoupleId, MediaId]]:
        return [(COUPLE, media_id) for media_id in self.ids]

    stale_reservations = never_attached = validation_to_retry = validation_overdue = _list


@dataclass
class BrokenAssets(InMemoryMediaAssetRepository):
    broken: MediaId | None = None

    def get_for_update(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        if media_id == self.broken:
            raise RuntimeError("row values")
        return super().get_for_update(couple_id, media_id)


@dataclass
class FailingAuditLog(InMemoryAuditLog):
    failures: list[str] = field(default_factory=list)

    def record(self, event: AuditEvent) -> None:
        if event.outcome == "failed":
            self.failures.append("failed")
            raise OSError("row values")
        super().record(event)


class World:
    def __init__(self, *assets: MediaAsset, audit: InMemoryAuditLog | None = None) -> None:
        self.assets = BrokenAssets({asset.id: asset for asset in assets})
        self.due = ListedMedia([asset.id for asset in assets])
        self.quotas = InMemoryMediaStorageRepository(limit_bytes=1000)
        self.quotas.save(StorageQuota(couple_id=COUPLE, used_bytes=500, reserved_bytes=500, limit_bytes=1000))
        self.changes = InMemoryChangeRecorder()
        self.audit = audit or InMemoryAuditLog()
        self.jobs = InMemoryJobQueue()
        uow, clock = InMemoryUnitOfWork(), FixedClock()
        deletion = DeleteAssets(self.assets, self.quotas, self.changes, self.audit, self.jobs)
        self.release = ReleaseStaleReservations(uow, clock, self.due, self.assets, self.quotas, self.jobs, self.audit)
        self.never_attached = DeleteNeverAttached(uow, clock, self.due, deletion)
        self.retry = RetryValidation(uow, clock, self.due, self.assets, self.jobs)
        self.give_up = GiveUpValidation(uow, clock, self.due, deletion)

    def quota(self) -> tuple[int, int]:
        quota = self.quotas.rows[COUPLE]
        return quota.used_bytes, quota.reserved_bytes


RELEASE: Callable[[World], CleanUp] = attrgetter("release")
NEVER_ATTACHED: Callable[[World], CleanUp] = attrgetter("never_attached")
RETRY: Callable[[World], CleanUp] = attrgetter("retry")
GIVE_UP: Callable[[World], CleanUp] = attrgetter("give_up")


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("clean_up", "asset", "done"),
    [
        (RELEASE, _reservation(HOUR), 1),
        (RELEASE, _reservation(HOUR - SECOND), 0),
        (NEVER_ATTACHED, _unattached(DAY), 1),
        (NEVER_ATTACHED, _unattached(DAY - SECOND), 0),
        (RETRY, _completed(DAY), 1),
        (RETRY, _completed(DAY - SECOND), 0),
        (RETRY, _completed(WEEK - SECOND), 1),
        (RETRY, _completed(WEEK), 0),
        (GIVE_UP, _completed(WEEK), 1),
        (GIVE_UP, _completed(WEEK - SECOND), 0),
    ],
)
def test_an_asset_is_due_exactly_at_the_limit(
    clean_up: Callable[[World], CleanUp], asset: MediaAsset, done: int
) -> None:
    world = World(asset)

    assert clean_up(world).execute() == CleanUpResult(done, ())

    assert bool(world.jobs.jobs) is bool(done)


@pytest.mark.req("REQ-F-MEM-10")
def test_a_stale_reservation_is_removed_without_a_sync_change() -> None:
    asset = _reservation(HOUR)
    world = World(asset)

    world.release.execute()

    assert world.assets.rows == {}
    assert world.quota() == (500, 420)
    assert [job.job for job in world.jobs.jobs] == ["media.delete_quarantine"]
    [event] = world.audit.events
    assert (event.action, event.actor, event.resolved_actor_type) == ("media.deleted", None, "system")
    assert (event.couple_id, event.entity_id) == (COUPLE, asset.id.value)
    assert event.changes["status"] == {"from": "pending", "to": None}
    assert world.changes.changes == []


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.parametrize(
    ("clean_up", "asset", "quota", "jobs"),
    [
        (NEVER_ATTACHED, _unattached(DAY), (430, 500), ["media.delete_objects"]),
        (GIVE_UP, _completed(WEEK), (500, 420), ["media.delete_objects", "media.delete_quarantine"]),
    ],
    ids=["never-attached", "give-up"],
)
def test_the_system_deletes_the_asset(
    clean_up: Callable[[World], CleanUp], asset: MediaAsset, quota: tuple[int, int], jobs: list[str]
) -> None:
    world = World(asset)

    clean_up(world).execute()

    assert world.assets.rows[asset.id] == replace(asset, status=MediaStatus.DELETED, updated_at=DEFAULT_NOW)
    assert world.quota() == quota
    assert [job.job for job in world.jobs.jobs] == jobs
    assert world.changes.changes == [RecordedChange(COUPLE, "media_asset", asset.id.value, None)]
    [event] = world.audit.events
    assert (event.action, event.actor, event.resolved_actor_type) == ("media.deleted", None, "system")


@pytest.mark.req("REQ-F-MEM-09")
def test_a_retry_only_enqueues_the_validation_under_a_dated_key() -> None:
    asset = _completed(DAY)
    world = World(asset)

    world.retry.execute()

    payload = {"couple_id": str(COUPLE), "media_id": str(asset.id)}
    key = f"media.validate:{asset.id}:{DEFAULT_NOW.date().isoformat()}"
    assert world.jobs.jobs == [EnqueuedJob("media.validate_asset", payload, key, "media", None)]
    assert world.assets.rows[asset.id] == asset
    assert (world.quota(), world.changes.changes, world.audit.events) == ((500, 500), [], [])


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("clean_up", "now_like"),
    [
        (RELEASE, replace(_reservation(2 * HOUR), completed_at=DEFAULT_NOW)),
        (RELEASE, _reservation(timedelta(0))),
        (RELEASE, None),
        (NEVER_ATTACHED, replace(_unattached(2 * DAY), attached_at=DEFAULT_NOW)),
        (RETRY, _unattached(2 * DAY)),
        (GIVE_UP, _unattached(8 * DAY)),
    ],
    ids=["completed", "reissued", "gone", "attached", "validated-retry", "validated-give-up"],
)
def test_an_asset_no_longer_due_after_the_listing_is_skipped(
    clean_up: Callable[[World], CleanUp], now_like: MediaAsset | None
) -> None:
    world = World() if now_like is None else World(now_like)
    world.due.ids = [_pending().id]

    assert clean_up(world).execute() == CleanUpResult(0, ())

    assert world.assets.rows == ({} if now_like is None else {now_like.id: now_like})
    assert (world.quota(), world.changes.changes, world.audit.events, world.jobs.jobs) == ((500, 500), [], [], [])


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("clean_up", "build", "age", "audited"),
    [
        (RELEASE, _reservation, HOUR, True),
        (NEVER_ATTACHED, _unattached, DAY, True),
        (RETRY, _completed, DAY, False),
        (GIVE_UP, _completed, WEEK, True),
    ],
    ids=["release", "never-attached", "retry", "give-up"],
)
def test_one_failing_asset_does_not_stop_the_others(
    clean_up: Callable[[World], CleanUp],
    build: Callable[[timedelta, int], MediaAsset],
    age: timedelta,
    audited: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken, fine = build(age, 100), build(age, 101)
    world = World(broken, fine)
    world.assets.broken = broken.id

    with caplog.at_level(logging.ERROR, logger="cherrylove.media"):
        result = clean_up(world).execute()

    assert result == CleanUpResult(1, (broken.id,))
    [record] = caplog.records
    logged = vars(record)
    assert (logged["media_id"], logged["couple_id"], logged["error"]) == (str(broken.id), str(COUPLE), "RuntimeError")
    assert record.exc_info is None
    failures = [event for event in world.audit.events if event.outcome == "failed"]
    assert [(event.action, event.entity_id, event.changes) for event in failures] == (
        [("media.deleted", broken.id.value, {"reason": {"from": None, "to": "RuntimeError"}})] if audited else []
    )


@pytest.mark.req("REQ-F-MEM-09")
def test_a_failing_failure_audit_does_not_stop_the_batch() -> None:
    broken, fine = _reservation(HOUR, 100), _reservation(HOUR, 101)
    audit = FailingAuditLog()
    world = World(broken, fine, audit=audit)
    world.assets.broken = broken.id

    assert world.release.execute() == CleanUpResult(1, (broken.id,))
    assert audit.failures == ["failed"]
    assert fine.id not in world.assets.rows
