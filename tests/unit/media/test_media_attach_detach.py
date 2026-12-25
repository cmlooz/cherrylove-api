"""Attach and detach (IMPL-API-001 F4.8; REQ-F-MEM-09/10, ADR-007 §1/§4, DEC-065, DEC-066, DEC-070)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from cherrylove.media.application.commands.attach_detach import AttachMedia, DetachMedia
from cherrylove.media.application.commands.delete_assets import DeleteAssets
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.errors import MediaRejected
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import FieldError
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder, RecordedChange
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.job_queue import EnqueuedJob, InMemoryJobQueue
from tests.fakes.media_repositories import InMemoryMediaAssetRepository, InMemoryMediaStorageRepository

NOW = DEFAULT_NOW + timedelta(hours=3)


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


OWNER, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


def _asset(
    tail: int,
    status: MediaStatus = MediaStatus.READY,
    *,
    owner: Actor = OWNER,
    kind: MediaKind = MediaKind.PHOTO,
    size: int = 80,
    completed: bool = True,
    attached: bool = False,
) -> MediaAsset:
    asset = MediaAsset.start(
        id=MediaId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=owner.couple_id,
        owner_id=owner.user_id,
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=size,
        now=DEFAULT_NOW,
    )
    return replace(
        asset,
        kind=kind,
        status=status,
        rejection_code=RejectionCode.UNDECODABLE if status is MediaStatus.REJECTED else None,
        stored_bytes=size - 10 if status is MediaStatus.READY else None,
        completed_at=DEFAULT_NOW if completed else None,
        ready_at=DEFAULT_NOW if status is MediaStatus.READY else None,
        attached_at=DEFAULT_NOW if attached else None,
    )


class World:
    def __init__(self, *assets: MediaAsset) -> None:
        self.assets = InMemoryMediaAssetRepository({asset.id: asset for asset in assets})
        self.quotas = InMemoryMediaStorageRepository(limit_bytes=1000)
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.jobs = InMemoryJobQueue()
        deletion = DeleteAssets(self.assets, self.quotas, self.changes, self.audit, self.jobs)
        self.attach = AttachMedia(FixedClock(NOW), self.assets)
        self.detach = DetachMedia(FixedClock(NOW), deletion)


GOOD = _asset(100)


@pytest.mark.req("REQ-F-MEM-09", "DEC-080")
@pytest.mark.parametrize(
    "bad",
    [
        _asset(101, owner=STRANGER),
        _asset(101, owner=PARTNER),
        _asset(101, kind=MediaKind.AUDIO),
        _asset(101, attached=True),
        _asset(101, MediaStatus.PENDING, completed=False),
        _asset(101, MediaStatus.REJECTED, owner=PARTNER),
        _asset(101, MediaStatus.REJECTED, kind=MediaKind.AUDIO),
        _asset(101, MediaStatus.REJECTED, attached=True),
        _asset(101, MediaStatus.DELETED),
        None,
    ],
    ids=[
        "other-couple",
        "partner",
        "kind",
        "attached",
        "not-completed",
        "partner-rejected",
        "kind-rejected",
        "attached-rejected",
        "deleted",
        "unknown",
    ],
)
def test_a_file_that_cannot_be_attached_refuses_the_whole_call(bad: MediaAsset | None) -> None:
    world = World(GOOD) if bad is None else World(GOOD, bad)
    refs = {"/media_ids/0": GOOD.id.value, "/media_ids/1": uuid7_at(DEFAULT_NOW, 101)}

    with pytest.raises(FieldError) as error:
        world.attach.execute(OWNER, refs, kinds={MediaKind.PHOTO})

    assert (error.value.pointer, error.value.field_code) == ("/media_ids/1", "invalid_media")
    assert world.assets.rows[GOOD.id] == GOOD
    assert bad is None or world.assets.rows[bad.id] == bad


@pytest.mark.req("DEC-080", "ADR-007")
def test_the_actors_own_rejected_file_answers_media_rejected_and_attaches_nothing() -> None:
    rejected = _asset(101, MediaStatus.REJECTED)
    world = World(GOOD, rejected)
    refs = {"/media_ids/0": GOOD.id.value, "/media_ids/1": rejected.id.value}

    with pytest.raises(MediaRejected) as error:
        world.attach.execute(OWNER, refs, kinds={MediaKind.PHOTO})

    assert (error.value.code, error.value.status) == ("media_rejected", 409)
    assert error.value.params == {"rejection_code": RejectionCode.UNDECODABLE}
    assert world.assets.rows == {GOOD.id: GOOD, rejected.id: rejected}


@pytest.mark.req("REQ-F-MEM-09")
def test_the_first_bad_reference_is_the_one_reported() -> None:
    refs = {"/b": uuid7_at(DEFAULT_NOW, 999), "/a": uuid7_at(DEFAULT_NOW, 1)}

    with pytest.raises(FieldError) as error:
        World().attach.execute(OWNER, refs, kinds={MediaKind.PHOTO})

    assert error.value.pointer == "/b"


@pytest.mark.req("REQ-F-MEM-09")
def test_a_file_referenced_twice_is_refused_at_the_second_reference() -> None:
    world = World(GOOD)

    with pytest.raises(FieldError) as error:
        world.attach.execute(OWNER, {"/0": GOOD.id.value, "/1": GOOD.id.value}, kinds={MediaKind.PHOTO})

    assert error.value.pointer == "/1"
    assert world.assets.rows[GOOD.id] == GOOD


@pytest.mark.req("REQ-F-MEM-09")
def test_attach_only_marks_ready_and_completed_files() -> None:
    pending = _asset(101, MediaStatus.PENDING, kind=MediaKind.VIDEO)
    world = World(GOOD, pending)

    refs = {"/0": GOOD.id.value, "/1": pending.id.value}
    world.attach.execute(OWNER, refs, kinds={MediaKind.PHOTO, MediaKind.VIDEO})

    for before in (GOOD, pending):
        after = world.assets.rows[before.id]
        assert after == replace(before, attached_at=NOW)
        assert after.updated_at == DEFAULT_NOW
    assert (world.changes.changes, world.audit.events, world.jobs.jobs, world.quotas.rows) == ([], [], [], {})


def _job(name: str, asset: MediaAsset, stamp: str, delay: timedelta | None = None) -> EnqueuedJob:
    payload = {"couple_id": str(asset.couple_id), "media_id": str(asset.id)}
    run_after = None if delay is None else NOW + delay
    return EnqueuedJob(name, payload, f"{name}:{asset.id}:{stamp}", "media", run_after)


@pytest.mark.req("REQ-F-MEM-10")
def test_detach_deletes_several_files_and_gives_their_bytes_back() -> None:
    ready = _asset(100, size=80, attached=True)
    pending = _asset(101, MediaStatus.PENDING, size=30)
    rejected = _asset(102, MediaStatus.REJECTED, size=40)
    world = World(ready, pending, rejected)
    couple = OWNER.couple_id
    world.quotas.save(StorageQuota(couple_id=couple, used_bytes=100, reserved_bytes=50, limit_bytes=1000))

    world.detach.execute(PARTNER, [rejected.id.value, ready.id.value, pending.id.value])

    deleted = [ready, pending, rejected]
    assert [world.assets.rows[asset.id] for asset in deleted] == [
        replace(asset, status=MediaStatus.DELETED, updated_at=NOW) for asset in deleted
    ]
    quota = world.quotas.rows[couple]
    assert (quota.used_bytes, quota.reserved_bytes) == (30, 20)
    assert world.changes.changes == [
        RecordedChange(couple, "media_asset", asset.id.value, PARTNER.user_id) for asset in deleted
    ]
    assert [(event.action, event.actor, event.entity_id) for event in world.audit.events] == [
        ("media.deleted", PARTNER, asset.id.value) for asset in deleted
    ]
    assert [event.changes["status"] for event in world.audit.events] == [
        {"from": asset.status.value, "to": "deleted"} for asset in deleted
    ]
    assert world.jobs.jobs == [
        _job("media.delete_objects", ready, NOW.isoformat()),
        _job("media.delete_objects", pending, NOW.isoformat()),
        _job("media.delete_quarantine", pending, DEFAULT_NOW.isoformat(), timedelta(minutes=20)),
        _job("media.delete_objects", rejected, NOW.isoformat()),
    ]


@pytest.mark.req("REQ-F-MEM-10")
def test_detaching_a_rejected_file_leaves_the_quota_alone() -> None:
    rejected = _asset(100, MediaStatus.REJECTED)
    world = World(rejected)

    world.detach.execute(OWNER, [rejected.id.value])

    assert world.quotas.rows == {}
    assert world.assets.rows[rejected.id].status is MediaStatus.DELETED


@pytest.mark.req("REQ-N-SEC-01")
def test_detach_ignores_missing_deleted_and_other_couples_files() -> None:
    deleted = _asset(100, MediaStatus.DELETED)
    theirs = _asset(101, owner=STRANGER)
    world = World(deleted, theirs)

    world.detach.execute(OWNER, [deleted.id.value, theirs.id.value, uuid7_at(DEFAULT_NOW, 999)])

    assert world.assets.rows == {deleted.id: deleted, theirs.id: theirs}
    assert (world.changes.changes, world.audit.events, world.jobs.jobs, world.quotas.rows) == ([], [], [], {})
