"""The `media.validate_asset` job through the runner (IMPL-API-001 F4.4; REQ-F-MEM-09/10, ADR-013 §2)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from django.db import connection

from cherrylove.identity.infrastructure.orm import Couple
from cherrylove.media import wiring
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.domain.asset import MediaAsset, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import quarantine_key
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.django_job_queue import run_job
from cherrylove.shared.infrastructure.orm import JobExecution
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject
from tests.integration.media.media_factories import member, new_asset

pytestmark = pytest.mark.integration

SIZE = 8


class BrokenStorage(InMemoryObjectStorage):
    def download(self, key: str, destination: Path) -> None:
        raise ConnectionError("storage is down")


def _use(monkeypatch: pytest.MonkeyPatch, storage: InMemoryObjectStorage) -> InMemoryObjectStorage:
    monkeypatch.setattr(wiring, "object_storage", lambda: storage)
    return storage


def _pending() -> tuple[Couple, MediaAsset]:
    couple, owner = member()
    provision_sync_state(CoupleId(couple.id))
    asset = new_asset(couple, owner, size_bytes=SIZE)
    DjangoMediaAssetRepository().add(asset)
    MediaStorageRow(couple_id=couple.id, reserved_bytes=SIZE).save(force_insert=True)
    return couple, asset


def _run(asset: MediaAsset, key: str | None = None) -> bool:
    payload: dict[str, object] = {"couple_id": str(asset.couple_id), "media_id": str(asset.id)}
    return bool(run_job.call(VALIDATE_ASSET, payload, key or f"media.validate:{asset.id}", "media"))


def _stored(asset: MediaAsset) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(asset.couple_id, asset.id)
    assert found is not None
    return found


def _reserved(couple: Couple) -> int:
    return MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get().reserved_bytes


def _audited(media_id: uuid.UUID) -> list[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT action, actor_type FROM audit_event WHERE entity_id = %s ORDER BY id", [media_id])
        return [(action, actor_type) for action, actor_type in cursor.fetchall()]


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("content", "code"), [(None, RejectionCode.OBJECT_MISSING), (b"short", RejectionCode.SIZE_MISMATCH)]
)
def test_a_bad_upload_is_rejected_once(
    monkeypatch: pytest.MonkeyPatch, content: bytes | None, code: RejectionCode
) -> None:
    storage = _use(monkeypatch, InMemoryObjectStorage())
    couple, asset = _pending()
    key = quarantine_key(asset.couple_id, asset.id)
    if content is not None:
        storage.objects[key] = StoredObject(content, "image/jpeg", "")

    assert _run(asset) is True
    assert _run(asset) is False
    assert _run(asset, f"test:{uuid.uuid4().hex}") is True  # a second delivery under another key

    assert (_stored(asset).status, _stored(asset).rejection_code) == (MediaStatus.REJECTED, code)
    assert _reserved(couple) == 0
    assert SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=asset.id.value).entity_type == "media_asset"
    assert SyncState.objects.get(couple_id=couple.id).last_seq == 1
    assert _audited(asset.id.value) == [("media.rejected", "system")]
    assert key not in storage.objects


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_the_declared_size_stays_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = _use(monkeypatch, InMemoryObjectStorage())
    couple, asset = _pending()
    storage.objects[quarantine_key(asset.couple_id, asset.id)] = StoredObject(b"x" * SIZE, "image/jpeg", "")

    assert _run(asset) is True

    assert _stored(asset).status is MediaStatus.PENDING
    assert _reserved(couple) == SIZE
    assert _audited(asset.id.value) == []


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_a_storage_failure_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, BrokenStorage())
    couple, asset = _pending()

    assert _run(asset) is False

    execution = JobExecution.objects.get(idempotency_key=f"media.validate:{asset.id}")
    assert (execution.status, execution.last_error_code) == (JobExecution.Status.RETRYING, "ConnectionError")
    assert _stored(asset).status is MediaStatus.PENDING
    assert _reserved(couple) == SIZE
