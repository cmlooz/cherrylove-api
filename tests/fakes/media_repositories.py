"""In-memory media repositories: IDs are unique across couples, reads are couple-scoped."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.ids import CoupleId


@dataclass
class InMemoryMediaAssetRepository:
    rows: dict[MediaId, MediaAsset] = field(default_factory=dict)

    def add(self, asset: MediaAsset) -> bool:
        if asset.id in self.rows:
            return False
        self.rows[asset.id] = asset
        return True

    def get_for_update(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        return self.get(couple_id, media_id)

    def get_many_for_update(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        return sorted(self.get_many(couple_id, media_ids), key=lambda asset: asset.id.value)

    def save(self, asset: MediaAsset) -> None:
        self.rows[asset.id] = asset

    def remove(self, asset: MediaAsset) -> None:
        del self.rows[asset.id]

    def get(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        asset = self.rows.get(media_id)
        return None if asset is None or asset.couple_id != couple_id else asset

    def get_many(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        return [asset for media_id in set(media_ids) if (asset := self.get(couple_id, media_id)) is not None]


@dataclass
class InMemoryMediaStorageRepository:
    limit_bytes: int
    rows: dict[CoupleId, StorageQuota] = field(default_factory=dict)

    def get_for_update(self, couple_id: CoupleId) -> StorageQuota:
        empty = StorageQuota(couple_id=couple_id, used_bytes=0, reserved_bytes=0, limit_bytes=self.limit_bytes)
        return self.rows.setdefault(couple_id, empty)

    def save(self, quota: StorageQuota) -> None:
        self.rows[quota.couple_id] = quota
