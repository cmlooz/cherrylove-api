"""PostgreSQL adapters of the media repositories."""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any, cast

import psycopg
from django.db import IntegrityError, transaction

from cherrylove.backoffice.application.public import media_limits
from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.media.infrastructure.mappers import to_columns, to_domain
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.shared.domain.ids import CoupleId

PRIMARY_KEY = "media_asset_pkey"


class DjangoMediaAssetRepository:
    def add(self, asset: MediaAsset) -> bool:
        row = self._row(asset)
        try:
            with transaction.atomic():  # savepoint: the caller's transaction survives a taken ID
                row.save(force_insert=True)
        except IntegrityError as error:
            cause = error.__cause__
            if isinstance(cause, psycopg.errors.UniqueViolation) and cause.diag.constraint_name == PRIMARY_KEY:
                return False
            raise
        return True

    def get_for_update(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        row = MediaAssetRow.objects.for_couple(couple_id).select_for_update().filter(id=media_id.value).first()
        return None if row is None else to_domain(row)

    def get_many_for_update(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        rows = (
            MediaAssetRow.objects.for_couple(couple_id)
            .select_for_update()
            .filter(id__in=[media_id.value for media_id in media_ids])
            .order_by("id")
        )
        return [to_domain(row) for row in rows]

    def save(self, asset: MediaAsset) -> None:
        self._row(asset).save(force_update=True)

    def remove(self, asset: MediaAsset) -> None:
        MediaAssetRow.objects.for_couple(asset.couple_id).filter(id=asset.id.value).delete()

    def get(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        row = MediaAssetRow.objects.for_couple(couple_id).filter(id=media_id.value).first()
        return None if row is None else to_domain(row)

    def get_many(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        rows = MediaAssetRow.objects.for_couple(couple_id).filter(id__in=[media_id.value for media_id in media_ids])
        return [to_domain(row) for row in rows]

    def _row(self, asset: MediaAsset) -> MediaAssetRow:
        return MediaAssetRow(**cast("dict[str, Any]", to_columns(asset)))


def _default_limit_bytes() -> int:
    return media_limits().couple_bytes


class DjangoMediaStorageRepository:
    def __init__(self, default_limit_bytes: Callable[[], int] = _default_limit_bytes) -> None:
        self._default_limit_bytes = default_limit_bytes

    def get_for_update(self, couple_id: CoupleId) -> StorageQuota:
        rows = MediaStorageRow.objects.for_couple(couple_id)
        # ON CONFLICT DO NOTHING: parallel first uses end with one row, which the next statement locks.
        rows.bulk_create([MediaStorageRow(couple_id=couple_id.value)], ignore_conflicts=True)
        row = rows.select_for_update().get()
        return StorageQuota(
            couple_id=couple_id,
            used_bytes=row.used_bytes,
            reserved_bytes=row.reserved_bytes,
            limit_bytes=self._default_limit_bytes() if row.limit_bytes is None else row.limit_bytes,
        )

    def save(self, quota: StorageQuota) -> None:
        MediaStorageRow.objects.for_couple(quota.couple_id).update(
            used_bytes=quota.used_bytes, reserved_bytes=quota.reserved_bytes
        )
