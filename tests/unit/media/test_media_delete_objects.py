"""Deletion jobs of stored objects (IMPL-API-001 F4.5; REQ-F-MEM-09, ADR-007 §3, DEC-065)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from cherrylove.media.application.commands.delete_objects import DeleteObjects, DeleteQuarantine
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus
from cherrylove.media.domain.keys import MediaId, Variant, quarantine_key, variant_key
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at
from tests.fakes.media_repositories import InMemoryMediaAssetRepository
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
MEDIA = MediaId(uuid7_at(DEFAULT_NOW, 100))
QUARANTINE = quarantine_key(COUPLE, MEDIA)
ORIGINAL = variant_key(COUPLE, MEDIA, Variant.ORIGINAL)


def _world(status: MediaStatus | None) -> tuple[InMemoryMediaAssetRepository, InMemoryObjectStorage]:
    assets = InMemoryMediaAssetRepository()
    if status is not None:
        asset = MediaAsset.start(
            id=MEDIA,
            couple_id=COUPLE,
            owner_id=UserId(uuid7_at(DEFAULT_NOW, 2)),
            kind=MediaKind.PHOTO,
            content_type="image/jpeg",
            size_bytes=8,
            now=DEFAULT_NOW,
        )
        assets.add(replace(asset, status=status))
    storage = InMemoryObjectStorage()
    for key in (QUARANTINE, ORIGINAL):
        storage.objects[key] = StoredObject(b"x", "image/jpeg", "")
    return assets, storage


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("status", "deleted"),
    [
        (None, True),
        (MediaStatus.PENDING, False),
        (MediaStatus.READY, True),
        (MediaStatus.REJECTED, True),
        (MediaStatus.DELETED, True),
    ],
)
def test_the_quarantine_object_goes_unless_the_id_is_pending(status: MediaStatus | None, deleted: bool) -> None:
    assets, storage = _world(status)
    DeleteQuarantine(assets, storage).execute(COUPLE, MEDIA)
    assert set(storage.objects) == ({ORIGINAL} if deleted else {QUARANTINE, ORIGINAL})


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("status", "deleted"),
    [
        (None, True),
        (MediaStatus.PENDING, False),
        (MediaStatus.READY, False),
        (MediaStatus.REJECTED, True),
        (MediaStatus.DELETED, True),
    ],
)
def test_the_stored_objects_go_only_when_the_asset_is_given_up(status: MediaStatus | None, deleted: bool) -> None:
    assets, storage = _world(status)
    DeleteObjects(assets, storage).execute(COUPLE, MEDIA)
    assert set(storage.objects) == ({QUARANTINE} if deleted else {QUARANTINE, ORIGINAL})
