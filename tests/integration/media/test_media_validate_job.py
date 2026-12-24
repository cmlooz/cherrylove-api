"""The `media.validate_asset` job through the runner (IMPL-API-001 F4.4-F4.5; REQ-F-MEM-09/10, ADR-013 §2)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

import pytest
from django.db import connection
from django_tasks_db.models import DBTaskResult
from PIL import Image

from cherrylove.identity.infrastructure.orm import Couple
from cherrylove.media import wiring
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import asset_prefix, quarantine_key
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.django_job_queue import run_job
from cherrylove.shared.infrastructure.orm import JobExecution
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject
from tests.integration.media.media_factories import make_audio, make_video, member, new_asset

pytestmark = pytest.mark.integration

SIZE = 8


class BrokenStorage(InMemoryObjectStorage):
    def download(self, key: str, destination: Path) -> bool:
        raise ConnectionError("storage is down")


@dataclass
class DeletedMeanwhileStorage(InMemoryObjectStorage):
    """The asset is deleted while its files are being uploaded."""

    delete: Callable[[], None] | None = None

    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None:
        assert self.delete is not None
        self.delete()
        super().upload(source, key, content_type=content_type, cache_control=cache_control)


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (800, 600), (255, 0, 0)).save(buffer, "JPEG")
    return buffer.getvalue()


def _use(monkeypatch: pytest.MonkeyPatch, storage: InMemoryObjectStorage) -> InMemoryObjectStorage:
    monkeypatch.setattr(wiring, "object_storage", lambda: storage)
    return storage


def _pending(
    size: int = SIZE, kind: MediaKind = MediaKind.PHOTO, content_type: str = "image/jpeg"
) -> tuple[Couple, MediaAsset]:
    couple, owner = member()
    provision_sync_state(CoupleId(couple.id))
    asset = replace(new_asset(couple, owner, size_bytes=size), kind=kind, declared_content_type=content_type)
    DjangoMediaAssetRepository().add(asset)
    MediaStorageRow(couple_id=couple.id, reserved_bytes=size).save(force_insert=True)
    return couple, asset


def _run(asset: MediaAsset, key: str | None = None) -> bool:
    payload: dict[str, object] = {"couple_id": str(asset.couple_id), "media_id": str(asset.id)}
    return bool(run_job.call(VALIDATE_ASSET, payload, key or f"media.validate:{asset.id}", "media"))


def _stored(asset: MediaAsset) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(asset.couple_id, asset.id)
    assert found is not None
    return found


def _run_enqueued(job: str, asset: MediaAsset) -> None:
    """Run the deletion job the validation left in the queue."""
    task = DBTaskResult.objects.get(args_kwargs__args__2__startswith=f"{job}:{asset.id}:")
    assert run_job.call(*task.args_kwargs["args"]) is True


def _quota(couple: Couple) -> tuple[int, int]:
    row = MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get()
    return row.used_bytes, row.reserved_bytes


def _reserved(couple: Couple) -> int:
    return _quota(couple)[1]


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
    _run_enqueued("media.delete_quarantine", asset)
    assert key not in storage.objects


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("kind", "count"), [(MediaKind.PHOTO, 3), (MediaKind.AVATAR, 2)])
def test_a_good_image_becomes_ready(monkeypatch: pytest.MonkeyPatch, kind: MediaKind, count: int) -> None:
    storage = _use(monkeypatch, InMemoryObjectStorage())
    content = _jpeg()
    couple, asset = _pending(len(content), kind)
    key = quarantine_key(asset.couple_id, asset.id)
    storage.objects[key] = StoredObject(content, "image/jpeg", "")

    assert _run(asset) is True

    prefix = asset_prefix(asset.couple_id, asset.id)
    stored = [item for name, item in storage.objects.items() if name.startswith(prefix)]
    total = sum(len(item.content) for item in stored)
    assert len(stored) == count
    assert (_stored(asset).status, _stored(asset).stored_bytes) == (MediaStatus.READY, total)
    assert _quota(couple) == (total, 0)
    assert _audited(asset.id.value) == [("media.ready", "system")]
    _run_enqueued("media.delete_quarantine", asset)
    assert key not in storage.objects


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ffmpeg_tools")
@pytest.mark.parametrize(
    ("kind", "content_type", "make", "count"),
    [(MediaKind.VIDEO, "video/mp4", make_video, 2), (MediaKind.AUDIO, "audio/mpeg", make_audio, 1)],
    ids=["video", "audio"],
)
def test_a_good_video_or_audio_becomes_ready(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    kind: MediaKind,
    content_type: str,
    make: Callable[[Path], Path],
    count: int,
) -> None:
    storage = _use(monkeypatch, InMemoryObjectStorage())
    content = make(tmp_path / "upload").read_bytes()
    couple, asset = _pending(len(content), kind, content_type)
    storage.objects[quarantine_key(asset.couple_id, asset.id)] = StoredObject(content, content_type, "")

    assert _run(asset) is True

    prefix = asset_prefix(asset.couple_id, asset.id)
    stored = [item for name, item in storage.objects.items() if name.startswith(prefix)]
    total = sum(len(item.content) for item in stored)
    assert len(stored) == count
    assert (_stored(asset).status, _stored(asset).stored_bytes) == (MediaStatus.READY, total)
    assert _quota(couple) == (total, 0)


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_an_asset_deleted_during_validation_leaves_no_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = DeletedMeanwhileStorage()
    _use(monkeypatch, storage)
    content = _jpeg()
    couple, asset = _pending(len(content))
    storage.objects[quarantine_key(asset.couple_id, asset.id)] = StoredObject(content, "image/jpeg", "")
    storage.delete = lambda: DjangoMediaAssetRepository().save(asset.delete(now=asset.updated_at))

    assert _run(asset) is True
    _run_enqueued("media.delete_objects", asset)

    prefix = asset_prefix(asset.couple_id, asset.id)
    assert not [name for name in storage.objects if name.startswith(prefix)]
    assert _stored(asset).status is MediaStatus.DELETED
    assert _quota(couple) == (0, len(content))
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
