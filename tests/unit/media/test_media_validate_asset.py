"""Validate asset use case (IMPL-API-001 F4.4-F4.5; REQ-F-MEM-09/10, ADR-007 §3, DEC-068)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from cherrylove.media.application.commands.delete_objects import DeleteObjects
from cherrylove.media.application.commands.validate_asset import ValidateAsset
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant, quarantine_key, variant_key
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.file_inspector import FakeFileInspector
from tests.fakes.job_queue import EnqueuedJob, InMemoryJobQueue
from tests.fakes.media_repositories import InMemoryMediaAssetRepository, InMemoryMediaStorageRepository
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject
from tests.fakes.unit_of_work import InMemoryUnitOfWork

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
MEDIA = MediaId(uuid7_at(DEFAULT_NOW, 100))
KEY = quarantine_key(COUPLE, MEDIA)
SIZE = 8
PAYLOAD = {"couple_id": str(COUPLE), "media_id": str(MEDIA)}
CACHE_CONTROL = "private, max-age=31536000, immutable"
QUARANTINE_DELETION = EnqueuedJob(
    "media.delete_quarantine",
    PAYLOAD,
    f"media.delete_quarantine:{MEDIA}:{DEFAULT_NOW.isoformat()}",
    "media",
    DEFAULT_NOW + timedelta(minutes=20),
)
OBJECT_DELETION = EnqueuedJob(
    "media.delete_objects", PAYLOAD, f"media.delete_objects:{MEDIA}:{DEFAULT_NOW.isoformat()}", "media", None
)


class BrokenDownload(InMemoryObjectStorage):
    def download(self, key: str, destination: Path) -> bool:
        raise ConnectionError("storage is down")


class BrokenUpload(InMemoryObjectStorage):
    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None:
        raise ConnectionError("storage is down")


class BrokenVariantUpload(InMemoryObjectStorage):
    """Stores the original and then fails."""

    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None:
        if key != variant_key(COUPLE, MEDIA, Variant.ORIGINAL):
            raise ConnectionError("storage is down")
        super().upload(source, key, content_type=content_type, cache_control=cache_control)


class World:
    def __init__(self, storage: InMemoryObjectStorage | None = None, kind: MediaKind = MediaKind.PHOTO) -> None:
        asset = MediaAsset.start(
            id=MEDIA,
            couple_id=COUPLE,
            owner_id=UserId(uuid7_at(DEFAULT_NOW, 2)),
            kind=kind,
            content_type="video/mp4" if kind is MediaKind.VIDEO else "image/jpeg",
            size_bytes=SIZE,
            now=DEFAULT_NOW,
        )
        self.assets = InMemoryMediaAssetRepository({MEDIA: asset})
        self.quotas = InMemoryMediaStorageRepository(limit_bytes=1000)
        self.quotas.save(StorageQuota(couple_id=COUPLE, used_bytes=0, reserved_bytes=SIZE, limit_bytes=1000))
        self.storage = storage or InMemoryObjectStorage()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.jobs = InMemoryJobQueue()
        self.inspector = FakeFileInspector()
        self.use_case = ValidateAsset(
            InMemoryUnitOfWork(),
            FixedClock(),
            self.assets,
            self.quotas,
            self.storage,
            self.changes,
            self.audit,
            self.jobs,
            {MediaKind.PHOTO: self.inspector},
        )

    def stored(self, content: bytes = b"x" * SIZE) -> None:
        self.storage.objects[KEY] = StoredObject(content, "image/jpeg", "")

    def becomes(self, status: MediaStatus) -> None:
        self.assets.save(replace(self.assets.rows[MEDIA], status=status))

    def run(self) -> None:
        self.use_case.execute(COUPLE, MEDIA)

    def quota(self) -> tuple[int, int]:
        quota = self.quotas.rows[COUPLE]
        return quota.used_bytes, quota.reserved_bytes

    def untouched(self) -> bool:
        return (self.quota(), self.changes.changes, self.audit.events) == ((0, SIZE), [], [])


@pytest.mark.req("REQ-F-MEM-09")
def test_a_good_upload_becomes_ready_once() -> None:
    world = World()
    world.stored()
    world.run()
    world.run()

    original, thumb, display = (
        variant_key(COUPLE, MEDIA, variant) for variant in (Variant.ORIGINAL, Variant.THUMB_400, Variant.DISPLAY_1600)
    )
    assert world.storage.objects == {
        KEY: StoredObject(b"x" * SIZE, "image/jpeg", ""),
        original: StoredObject(b"x" * SIZE, "image/jpeg", CACHE_CONTROL),
        thumb: StoredObject(b"thumb_400", "image/webp", CACHE_CONTROL),
        display: StoredObject(b"display_1600", "image/webp", CACHE_CONTROL),
    }
    asset = world.assets.rows[MEDIA]
    stored_bytes = SIZE + len(b"thumb_400") + len(b"display_1600")
    assert (asset.status, asset.stored_bytes) == (MediaStatus.READY, stored_bytes)
    assert asset.variants == (Variant.THUMB_400, Variant.DISPLAY_1600)
    assert world.jobs.jobs == [QUARANTINE_DELETION]


@pytest.mark.req("REQ-F-MEM-10")
def test_a_ready_upload_settles_the_quota_and_is_recorded() -> None:
    world = World()
    world.stored()
    world.run()
    assert world.quota() == (world.assets.rows[MEDIA].stored_bytes, 0)
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("media_asset", MEDIA.value, None)
    ]
    assert [(e.action, e.resolved_actor_type) for e in world.audit.events] == [("media.ready", "system")]


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("content", "verdict", "code"),
    [
        (None, None, RejectionCode.OBJECT_MISSING),
        (b"short", None, RejectionCode.SIZE_MISMATCH),
        (b"x" * SIZE, RejectionCode.TYPE_MISMATCH, RejectionCode.TYPE_MISMATCH),
        (b"x" * SIZE, RejectionCode.UNDECODABLE, RejectionCode.UNDECODABLE),
        (b"x" * SIZE, RejectionCode.TOO_MANY_PIXELS, RejectionCode.TOO_MANY_PIXELS),
    ],
)
def test_a_bad_upload_is_rejected_once(
    content: bytes | None, verdict: RejectionCode | None, code: RejectionCode
) -> None:
    world = World()
    world.inspector.rejection = verdict
    if content is not None:
        world.stored(content)
    world.run()
    world.run()
    asset = world.assets.rows[MEDIA]
    assert (asset.status, asset.rejection_code) == (MediaStatus.REJECTED, code)
    assert world.quota() == (0, 0)
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("media_asset", MEDIA.value, None)
    ]
    assert [(e.action, e.resolved_actor_type) for e in world.audit.events] == [("media.rejected", "system")]
    assert world.jobs.jobs == [QUARANTINE_DELETION, OBJECT_DELETION]
    assert set(world.storage.objects) <= {KEY}


@pytest.mark.req("REQ-F-MEM-09")
def test_a_kind_without_inspector_stays_pending() -> None:
    world = World(kind=MediaKind.VIDEO)
    world.stored()
    world.run()
    assert world.assets.rows[MEDIA].status is MediaStatus.PENDING
    assert world.untouched()
    assert world.jobs.jobs == []
    assert set(world.storage.objects) == {KEY}


@pytest.mark.req("REQ-F-MEM-09")
def test_a_rejection_deletes_what_a_failed_attempt_stored() -> None:
    world = World(BrokenVariantUpload())
    world.stored()
    with pytest.raises(ConnectionError):
        world.run()
    assert set(world.storage.objects) == {KEY, variant_key(COUPLE, MEDIA, Variant.ORIGINAL)}

    world.inspector.rejection = RejectionCode.UNDECODABLE
    world.run()

    assert world.jobs.jobs == [QUARANTINE_DELETION, OBJECT_DELETION]
    DeleteObjects(world.assets, world.storage).execute(COUPLE, MEDIA)
    assert set(world.storage.objects) == {KEY}


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize("status", [MediaStatus.DELETED, MediaStatus.REJECTED])
def test_the_objects_of_an_asset_given_up_meanwhile_are_deleted_later(status: MediaStatus) -> None:
    world = World()
    world.stored()
    world.inspector.meanwhile = lambda: world.becomes(status)
    world.run()
    assert world.assets.rows[MEDIA].status is status
    assert world.untouched()
    assert world.jobs.jobs == [OBJECT_DELETION]


@pytest.mark.req("REQ-F-MEM-09")
def test_a_parallel_validation_that_won_keeps_its_objects() -> None:
    world = World()
    world.stored()
    world.inspector.meanwhile = lambda: world.becomes(MediaStatus.READY)
    world.run()
    assert world.untouched()
    assert world.jobs.jobs == []


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize("storage", [BrokenDownload, BrokenUpload])
def test_a_storage_failure_propagates(storage: type[InMemoryObjectStorage]) -> None:
    world = World(storage())
    world.stored()
    with pytest.raises(ConnectionError):
        world.run()
    assert world.assets.rows[MEDIA].status is MediaStatus.PENDING
    assert world.untouched()
    assert world.jobs.jobs == []
