"""The media tables and their repositories (IMPL-API-001 F4.3; REQ-F-MEM-10, DEC-078, ADR-007 §4)."""

from __future__ import annotations

import uuid

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from cherrylove.media.domain.asset import RejectionCode
from cherrylove.media.domain.keys import Variant
from cherrylove.media.infrastructure.orm import MediaAsset as AssetRow
from cherrylove.media.infrastructure.orm import MediaStorage as StorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository, DjangoMediaStorageRepository
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.shared.infrastructure.scoping import UnscopedQueryError
from tests.integration.cards.factories import CREATED_AT
from tests.integration.media.media_factories import member, new_asset

pytestmark = pytest.mark.integration


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db
def test_an_asset_is_read_back_as_it_was_saved() -> None:
    repository = DjangoMediaAssetRepository()
    asset = new_asset(*member())
    assert repository.add(asset) is True
    assert repository.get(asset.couple_id, asset.id) == asset

    ready = asset.complete(now=CREATED_AT).mark_ready(
        stored_bytes=150, variants=(Variant.THUMB_400, Variant.DISPLAY_1600), now=CREATED_AT
    )
    repository.save(ready)
    assert repository.get_for_update(asset.couple_id, asset.id) == ready


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db
def test_get_for_update_locks_the_row() -> None:
    repository = DjangoMediaAssetRepository()
    asset = new_asset(*member())
    repository.add(asset)
    with CaptureQueriesContext(connection) as queries:
        repository.get_for_update(asset.couple_id, asset.id)
    [query] = queries
    assert 'FROM "media_asset"' in query["sql"]
    assert "FOR UPDATE" in query["sql"]


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db
def test_a_rejection_is_read_back() -> None:
    repository = DjangoMediaAssetRepository()
    asset = new_asset(*member())
    repository.add(asset)
    rejected = asset.reject(RejectionCode.OBJECT_MISSING, now=CREATED_AT)
    repository.save(rejected)
    assert repository.get(asset.couple_id, asset.id) == rejected


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db
def test_an_id_taken_by_another_couple_gives_false_and_stays_hidden() -> None:
    repository = DjangoMediaAssetRepository()
    first = new_asset(*member())
    repository.add(first)
    other = new_asset(*member(), media_id=first.id)
    assert repository.add(other) is False
    assert repository.get(other.couple_id, first.id) is None
    assert repository.get_for_update(other.couple_id, first.id) is None
    assert repository.get(first.couple_id, first.id) == first


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db
def test_the_owner_must_be_a_member_of_the_couple() -> None:
    couple, _ = member()
    _, outsider = member()
    with pytest.raises(IntegrityError, match="media_asset_owner_membership_fk"), transaction.atomic():
        DjangoMediaAssetRepository().add(new_asset(couple, outsider))


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.django_db
@pytest.mark.parametrize(("column", "constraint"), [("kind", "media_asset_kind"), ("status", "media_asset_status")])
def test_kind_and_status_are_closed_lists(column: str, constraint: str) -> None:
    asset = new_asset(*member())
    DjangoMediaAssetRepository().add(asset)
    rows = AssetRow.objects.for_couple(asset.couple_id).filter(id=asset.id.value)
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        rows.update(**{column: "other"})


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db
@pytest.mark.parametrize("column", ["used_bytes", "reserved_bytes"])
def test_the_counters_are_never_negative(column: str) -> None:
    couple, _ = member()
    couple_id = CoupleId(couple.id)
    DjangoMediaStorageRepository().get_for_update(couple_id)
    with pytest.raises(IntegrityError, match="media_storage_not_negative"), transaction.atomic():
        StorageRow.objects.for_couple(couple_id).update(**{column: -1})


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db
def test_a_storage_row_needs_a_couple() -> None:
    # The FK is deferred, so it is checked on demand instead of at commit.
    with pytest.raises(IntegrityError, match="couple_id"), transaction.atomic():
        DjangoMediaStorageRepository().get_for_update(CoupleId(uuid.uuid7()))
        connections["default"].check_constraints()


@pytest.mark.req("REQ-F-MEM-10", "REQ-F-ADM-05")
@pytest.mark.django_db
def test_the_storage_row_is_created_on_first_use_and_the_override_wins() -> None:
    couple, _ = member()
    couple_id = CoupleId(couple.id)
    repository = DjangoMediaStorageRepository(lambda: 1000)

    first = repository.get_for_update(couple_id)
    assert (first.used_bytes, first.reserved_bytes, first.limit_bytes) == (0, 0, 1000)
    repository.save(first.reserve(10))
    assert StorageRow.objects.for_couple(couple_id).get().limit_bytes is None

    StorageRow.objects.for_couple(couple_id).update(limit_bytes=50)
    again = repository.get_for_update(couple_id)
    assert (again.reserved_bytes, again.limit_bytes) == (10, 50)


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db
def test_media_rows_are_reachable_only_through_the_couple() -> None:
    with pytest.raises(UnscopedQueryError):
        AssetRow.objects.all()
    with pytest.raises(UnscopedQueryError):
        StorageRow.objects.all()
