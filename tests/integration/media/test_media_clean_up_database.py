"""The clean-ups against real tables and jobs (IMPL-API-001 F4.8; REQ-F-MEM-09/10, ADR-007 §4, DEC-071)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from django.db import transaction
from django_tasks_db.models import DBTaskResult
from PIL import Image

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media import wiring
from cherrylove.media.application import public
from cherrylove.media.application.commands.create_upload import CreateUploadCommand
from cherrylove.media.application.commands.validate_asset import VALIDATE_ASSET
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant, quarantine_key, variant_key
from cherrylove.media.infrastructure.due_media import DjangoDueMedia
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.django_job_queue import run_job
from cherrylove.shared.infrastructure.orm import JobExecution
from cherrylove.sync.application.public import provision_sync_state
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.clock import FixedClock
from tests.fakes.object_storage import InMemoryObjectStorage, StoredObject
from tests.integration.cards.factories import CREATED_AT
from tests.integration.media.media_factories import member, new_asset

pytestmark = pytest.mark.integration

NOW = CREATED_AT + timedelta(days=30)
HOUR, DAY, SECOND = timedelta(hours=1), timedelta(days=1), timedelta(seconds=1)


def _actor(couple: Couple, user: User) -> Actor:
    membership = Membership(UserId(user.id), CoupleId(couple.id), "es")
    return InMemoryActorResolver(membership).resolve(membership.user_id)


def _use(monkeypatch: pytest.MonkeyPatch) -> InMemoryObjectStorage:
    storage = InMemoryObjectStorage()
    monkeypatch.setattr(wiring, "object_storage", lambda: storage)
    return storage


def _add(couple: Couple, owner: User, change: Callable[[MediaAsset], MediaAsset], size: int = 8) -> MediaAsset:
    asset = change(new_asset(couple, owner, size_bytes=size))
    assert DjangoMediaAssetRepository().add(asset)
    return asset


def _ready(asset: MediaAsset, ready_at: datetime) -> MediaAsset:
    return replace(asset, status=MediaStatus.READY, stored_bytes=8, completed_at=ready_at, ready_at=ready_at)


def _stored(asset: MediaAsset) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(asset.couple_id, asset.id)
    assert found is not None
    return found


def _run_enqueued(job: str, media_id: MediaId) -> None:
    task = DBTaskResult.objects.get(args_kwargs__args__2__startswith=f"{job}:{media_id}:")
    assert run_job.call(*task.args_kwargs["args"]) is True


def _couple_with_assets(age: timedelta) -> tuple[CoupleId, list[MediaAsset]]:
    """One due asset per clean-up, `age` past its limit, among others that none of them may list."""
    couple, owner = member()

    def add(change: Callable[[MediaAsset], MediaAsset]) -> MediaAsset:
        return _add(couple, owner, change)

    due = [
        add(lambda a: replace(a, updated_at=NOW - HOUR - age)),
        add(lambda a: _ready(a, NOW - DAY - age)),
        add(lambda a: replace(a, completed_at=NOW - DAY - age)),
        add(lambda a: replace(a, completed_at=NOW - 7 * DAY - age)),
    ]
    # Not due by one second, or not in a state the clean-ups look at.
    add(lambda a: replace(a, updated_at=NOW - HOUR + SECOND))
    add(lambda a: _ready(a, NOW - DAY + SECOND))
    add(lambda a: replace(_ready(a, NOW - 2 * DAY), attached_at=NOW))
    add(lambda a: replace(a, completed_at=NOW - DAY + SECOND, updated_at=NOW))
    add(lambda a: replace(a, status=MediaStatus.DELETED))
    add(lambda a: a.reject(RejectionCode.UNDECODABLE, now=CREATED_AT))
    return CoupleId(couple.id), due


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_due_media_lists_the_due_ids_of_every_couple() -> None:
    newer_couple, newer = _couple_with_assets(timedelta(0))
    older_couple, older = _couple_with_assets(SECOND)

    due = DjangoDueMedia()
    queries = [due.stale_reservations, due.never_attached, due.validation_to_retry, due.validation_overdue]
    for query, first, second in zip(queries, older, newer, strict=True):
        listed = [pair for pair in query(NOW) if pair[0] in (newer_couple, older_couple)]
        assert listed == [(older_couple, first.id), (newer_couple, second.id)]


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_a_removed_reservation_starts_again_and_the_late_job_spares_it(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = _use(monkeypatch)
    couple, owner = member()
    command = CreateUploadCommand(
        actor=_actor(couple, owner),
        media_id=uuid.uuid7(),
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=8,
    )
    media_id = MediaId(command.media_id)
    wiring.create_upload().execute(command)
    later = FixedClock(datetime.now(UTC) + 2 * HOUR)

    result = replace(wiring.release_stale_reservations(), clock=later).execute()

    assert media_id not in result.failed
    assert DjangoMediaAssetRepository().get(CoupleId(couple.id), media_id) is None

    wiring.create_upload().execute(command)
    key = quarantine_key(CoupleId(couple.id), media_id)
    storage.objects[key] = StoredObject(b"new", "image/jpeg", "")
    _run_enqueued("media.delete_quarantine", media_id)

    assert key in storage.objects
    assert MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get().reserved_bytes == 8


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_the_objects_of_a_deleted_asset_are_removed_by_its_job(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = _use(monkeypatch)
    couple, owner = member()
    provision_sync_state(CoupleId(couple.id))
    asset = _add(couple, owner, lambda a: _ready(a, CREATED_AT))
    MediaStorageRow(couple_id=couple.id, used_bytes=8).save(force_insert=True)
    key = variant_key(asset.couple_id, asset.id, Variant.ORIGINAL)
    storage.objects[key] = StoredObject(b"x", "image/jpeg", "")

    with transaction.atomic():
        public.detach(_actor(couple, owner), [asset.id.value])
    _run_enqueued("media.delete_objects", asset.id)

    assert key not in storage.objects


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_a_validation_that_failed_for_good_runs_again(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = _use(monkeypatch)
    buffer = BytesIO()
    Image.new("RGB", (800, 600), (255, 0, 0)).save(buffer, "JPEG")
    content = buffer.getvalue()
    couple, owner = member()
    provision_sync_state(CoupleId(couple.id))
    asset = _add(couple, owner, lambda a: replace(a, completed_at=NOW - DAY), size=len(content))
    MediaStorageRow(couple_id=couple.id, reserved_bytes=len(content)).save(force_insert=True)
    storage.objects[quarantine_key(asset.couple_id, asset.id)] = StoredObject(content, "image/jpeg", "")
    JobExecution.objects.create(
        idempotency_key=f"media.validate:{asset.id}", job=VALIDATE_ASSET, status=JobExecution.Status.FAILED
    )

    result = replace(wiring.retry_validation(), clock=FixedClock(NOW)).execute()
    _run_enqueued("media.validate", asset.id)

    assert asset.id not in result.failed
    assert _stored(asset).status is MediaStatus.READY
