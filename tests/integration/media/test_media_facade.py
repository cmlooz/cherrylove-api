"""The media facade inside a caller's transaction (IMPL-API-001 F4.8; REQ-F-MEM-09/10, ADR-007 §1/§4)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from django.db import connection, transaction
from django.db.transaction import TransactionManagementError
from django.test.utils import CaptureQueriesContext
from django_tasks_db.models import DBTaskResult

from cherrylove.identity.infrastructure.orm import Couple, CoupleMembership, User
from cherrylove.media.application import public
from cherrylove.media.domain.asset import MediaAsset, MediaStatus, RejectionCode
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import FieldError
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex
from tests.fakes.actor import InMemoryActorResolver
from tests.integration.cards.factories import CREATED_AT
from tests.integration.media.media_factories import member, new_asset

pytestmark = pytest.mark.integration

SIZE = 100


def _actor(couple: Couple, user: User) -> Actor:
    membership = Membership(UserId(user.id), CoupleId(couple.id), "es")
    return InMemoryActorResolver(membership).resolve(membership.user_id)


def _world() -> tuple[Couple, Actor, list[MediaAsset]]:
    """A couple with two ready files."""
    couple, owner = member()
    provision_sync_state(CoupleId(couple.id))
    assets = [
        replace(
            new_asset(couple, owner, size_bytes=SIZE), status=MediaStatus.READY, stored_bytes=SIZE, ready_at=CREATED_AT
        )
        for _ in range(2)
    ]
    for asset in assets:
        DjangoMediaAssetRepository().add(asset)
    MediaStorageRow(couple_id=couple.id, used_bytes=2 * SIZE).save(force_insert=True)
    return couple, _actor(couple, owner), assets


def _refs(assets: list[MediaAsset]) -> dict[str, uuid.UUID]:
    return {f"/media_ids/{index}": asset.id.value for index, asset in enumerate(assets)}


def _stored(asset: MediaAsset) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(asset.couple_id, asset.id)
    assert found is not None
    return found


def _used(couple: Couple) -> int:
    return MediaStorageRow.objects.for_couple(CoupleId(couple.id)).get().used_bytes


def _jobs(asset: MediaAsset) -> int:
    return DBTaskResult.objects.filter(args_kwargs__args__2__startswith=f"media.delete_objects:{asset.id}:").count()


def _audited(media_id: uuid.UUID) -> list[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT action FROM audit_event WHERE entity_id = %s ORDER BY id", [media_id])
        return [action for (action,) in cursor.fetchall()]


def _synced(couple: Couple) -> int:
    return SyncEntityIndex.objects.filter(couple_id=couple.id).count()


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_attach_and_detach_through_the_facade() -> None:
    couple, actor, assets = _world()

    with transaction.atomic():
        public.attach(actor, _refs(assets), kinds={public.MediaKind.PHOTO})

    attached = [_stored(asset) for asset in assets]
    assert all(asset.attached_at is not None and asset.updated_at == CREATED_AT for asset in attached)
    assert (_synced(couple), _used(couple)) == (0, 2 * SIZE)

    with transaction.atomic():
        public.detach(actor, [asset.id.value for asset in assets])

    assert [_stored(asset).status for asset in assets] == [MediaStatus.DELETED] * 2
    assert (_synced(couple), _used(couple)) == (2, 0)
    assert [_jobs(asset) for asset in assets] == [1, 1]
    assert [_audited(asset.id.value) for asset in assets] == [["media.deleted"]] * 2


def _rejected(couple: Couple, owner_id: uuid.UUID) -> MediaAsset:
    asset = replace(
        new_asset(couple, User.objects.get(id=owner_id), size_bytes=SIZE),
        status=MediaStatus.REJECTED,
        rejection_code=RejectionCode.UNDECODABLE,
    )
    DjangoMediaAssetRepository().add(asset)
    return asset


@pytest.mark.req("DEC-080", "ADR-007")
@pytest.mark.django_db(transaction=True)
def test_an_own_rejected_file_is_a_409_and_nothing_is_attached() -> None:
    couple, actor, assets = _world()
    rejected = _rejected(couple, actor.user_id.value)

    with pytest.raises(public.MediaRejected) as error, transaction.atomic():
        public.attach(actor, _refs([assets[0], rejected]), kinds={public.MediaKind.PHOTO})

    assert (error.value.code, error.value.status) == ("media_rejected", 409)
    assert error.value.params == {"rejection_code": RejectionCode.UNDECODABLE}
    assert _stored(assets[0]).attached_at is None


@pytest.mark.req("DEC-080", "ADR-007")
@pytest.mark.django_db(transaction=True)
def test_a_rejected_file_of_the_partner_is_only_invalid_media() -> None:
    couple, actor, assets = _world()
    partner = User.objects.create_user(f"m.{uuid.uuid4().hex[:8]}@example.com", "correct horse battery", name="P")
    CoupleMembership.objects.create(couple=couple, user=partner, slot=2)
    rejected = _rejected(couple, partner.id)

    with pytest.raises(FieldError) as error, transaction.atomic():
        public.attach(actor, _refs([assets[0], rejected]), kinds={public.MediaKind.PHOTO})

    assert (error.value.pointer, error.value.field_code) == ("/media_ids/1", "invalid_media")
    assert _stored(assets[0]).attached_at is None


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_a_rollback_of_the_caller_leaves_no_change_and_no_job() -> None:
    couple, actor, assets = _world()

    with pytest.raises(RuntimeError), transaction.atomic():
        public.attach(actor, _refs(assets), kinds={public.MediaKind.PHOTO})
        public.detach(actor, [asset.id.value for asset in assets])
        raise RuntimeError("the caller failed")

    assert [_stored(asset) for asset in assets] == assets
    assert (_synced(couple), _used(couple)) == (0, 2 * SIZE)
    assert [_jobs(asset) for asset in assets] == [0, 0]
    assert [_audited(asset.id.value) for asset in assets] == [[], []]


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db(transaction=True)
def test_the_facade_needs_the_callers_transaction() -> None:
    _, actor, assets = _world()

    with pytest.raises(TransactionManagementError):
        public.attach(actor, _refs(assets), kinds={public.MediaKind.PHOTO})
    with pytest.raises(TransactionManagementError):
        public.detach(actor, [asset.id.value for asset in assets])

    assert [_stored(asset) for asset in assets] == assets


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
def test_all_the_files_are_locked_at_once_before_the_storage() -> None:
    _, actor, assets = _world()

    with transaction.atomic(), CaptureQueriesContext(connection) as queries:
        public.detach(actor, [asset.id.value for asset in assets])

    locks = [query["sql"] for query in queries if "FOR UPDATE" in query["sql"]]
    assert len(locks) == 2
    assert 'FROM "media_asset"' in locks[0]
    assert all(asset.id.value.hex in locks[0].replace("-", "") for asset in assets)
    assert 'FROM "media_storage"' in locks[1]
