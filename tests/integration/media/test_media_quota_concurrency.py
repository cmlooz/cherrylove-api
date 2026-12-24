"""Parallel reservations never pass the couple's limit (IMPL-API-001 F4.3; REQ-F-MEM-10, ADR-007 §4)."""

from __future__ import annotations

import threading

import pytest
from django.db import connection, transaction

from cherrylove.media.domain.errors import QuotaExceeded
from cherrylove.media.infrastructure.orm import MediaAsset as AssetRow
from cherrylove.media.infrastructure.orm import MediaStorage as StorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository, DjangoMediaStorageRepository
from cherrylove.shared.domain.ids import CoupleId
from tests.integration.media.media_factories import member, new_asset

pytestmark = pytest.mark.integration

UPLOADS = 20
SIZE = 100
FIT = 7
LIMIT = FIT * SIZE + SIZE // 2


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("row_exists", [True, False], ids=["row_exists", "first_use"])
def test_parallel_reservations_never_pass_the_limit(row_exists: bool) -> None:
    couple, owner = member()
    couple_id = CoupleId(couple.id)
    assets = DjangoMediaAssetRepository()
    storage = DjangoMediaStorageRepository(lambda: LIMIT)
    if row_exists:
        with transaction.atomic():
            storage.get_for_update(couple_id)
    uploads = [new_asset(couple, owner, size_bytes=SIZE) for _ in range(UPLOADS)]
    start_together = threading.Barrier(UPLOADS, timeout=10)
    accepted: list[int] = []
    refused: list[int] = []

    def reserve(index: int) -> None:
        asset = uploads[index]
        try:
            start_together.wait()
            with transaction.atomic():
                assert assets.add(asset)
                storage.save(storage.get_for_update(couple_id).reserve(asset.declared_size))
            accepted.append(asset.declared_size)
        except QuotaExceeded:
            refused.append(asset.declared_size)
        finally:
            connection.close()

    threads = [threading.Thread(target=reserve, args=(index,)) for index in range(UPLOADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert (len(accepted), len(refused)) == (FIT, UPLOADS - FIT)
    row = StorageRow.objects.for_couple(couple_id).get()
    assert row.reserved_bytes == sum(accepted) <= LIMIT
    # A refused reservation rolls its asset back.
    assert AssetRow.objects.for_couple(couple_id).count() == FIT
