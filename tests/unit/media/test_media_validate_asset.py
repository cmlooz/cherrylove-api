"""Validate asset use case (IMPL-API-001 F4.4; REQ-F-MEM-09/10, ADR-007 §3, DEC-068)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from cherrylove.media.application.commands.validate_asset import ValidateAsset
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, quarantine_key
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.media_repositories import InMemoryMediaAssetRepository, InMemoryMediaStorageRepository
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject
from tests.fakes.unit_of_work import InMemoryUnitOfWork

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
MEDIA = MediaId(uuid7_at(DEFAULT_NOW, 100))
KEY = quarantine_key(COUPLE, MEDIA)
SIZE = 8


class BrokenStorage(InMemoryObjectStorage):
    def download(self, key: str, destination: Path) -> None:
        raise ConnectionError("storage is down")


@dataclass
class OvertakenStorage(InMemoryObjectStorage):
    """The asset changes status while the file is being read."""

    assets: InMemoryMediaAssetRepository | None = None

    def download(self, key: str, destination: Path) -> None:
        assert self.assets is not None
        self.assets.save(replace(self.assets.rows[MEDIA], status=MediaStatus.DELETED))
        super().download(key, destination)


class World:
    def __init__(self, storage: InMemoryObjectStorage | None = None) -> None:
        asset = MediaAsset.start(
            id=MEDIA,
            couple_id=COUPLE,
            owner_id=UserId(uuid7_at(DEFAULT_NOW, 2)),
            kind=MediaKind.PHOTO,
            content_type="image/jpeg",
            size_bytes=SIZE,
            now=DEFAULT_NOW,
        )
        self.assets = InMemoryMediaAssetRepository({MEDIA: asset})
        self.quotas = InMemoryMediaStorageRepository(limit_bytes=1000)
        self.quotas.save(StorageQuota(couple_id=COUPLE, used_bytes=0, reserved_bytes=SIZE, limit_bytes=1000))
        self.storage = storage or InMemoryObjectStorage()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = ValidateAsset(
            InMemoryUnitOfWork(), FixedClock(), self.assets, self.quotas, self.storage, self.changes, self.audit
        )

    def stored(self, content: bytes) -> None:
        self.storage.objects[KEY] = StoredObject(content, "image/jpeg", "")

    def run(self) -> None:
        self.use_case.execute(COUPLE, MEDIA)

    def untouched(self) -> bool:
        return (self.quotas.rows[COUPLE].reserved_bytes, self.changes.changes, self.audit.events) == (SIZE, [], [])


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("content", "code"), [(None, RejectionCode.OBJECT_MISSING), (b"short", RejectionCode.SIZE_MISMATCH)]
)
def test_a_bad_upload_is_rejected_once(content: bytes | None, code: RejectionCode) -> None:
    world = World()
    if content is not None:
        world.stored(content)
    world.run()
    world.run()
    asset = world.assets.rows[MEDIA]
    assert (asset.status, asset.rejection_code) == (MediaStatus.REJECTED, code)
    assert world.quotas.rows[COUPLE].reserved_bytes == 0
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("media_asset", MEDIA.value, None)
    ]
    assert [(e.action, e.resolved_actor_type) for e in world.audit.events] == [("media.rejected", "system")]
    assert KEY not in world.storage.objects


@pytest.mark.req("REQ-F-MEM-09")
def test_the_declared_size_stays_pending() -> None:
    world = World()
    world.stored(b"x" * SIZE)
    world.run()
    assert world.assets.rows[MEDIA].status is MediaStatus.PENDING
    assert world.untouched()
    assert KEY in world.storage.objects


@pytest.mark.req("REQ-F-MEM-09")
def test_an_asset_that_changed_meanwhile_is_left_alone() -> None:
    storage = OvertakenStorage()
    world = World(storage)
    storage.assets = world.assets
    world.run()
    assert world.assets.rows[MEDIA].status is MediaStatus.DELETED
    assert world.untouched()


@pytest.mark.req("REQ-F-MEM-09")
def test_a_storage_failure_propagates() -> None:
    world = World(BrokenStorage())
    with pytest.raises(ConnectionError):
        world.run()
    assert world.untouched()
