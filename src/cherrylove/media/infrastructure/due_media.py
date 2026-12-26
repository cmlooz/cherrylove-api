"""The due-media queries of the clean-ups (ADR-007 §4, DEC-071).

The only cross-couple read of media: it returns IDs only. Each filter mirrors a predicate of `MediaAsset`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime

from cherrylove.media.domain.asset import (
    ATTACH_GRACE,
    RESERVATION_TTL,
    VALIDATION_GIVE_UP_AFTER,
    VALIDATION_RETRY_AFTER,
    MediaStatus,
)
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.shared.domain.ids import CoupleId


class DjangoDueMedia:
    def stale_reservations(self, now: datetime) -> list[tuple[CoupleId, MediaId]]:
        rows = MediaAssetRow.unscoped.filter(
            status=MediaStatus.PENDING, completed_at__isnull=True, updated_at__lte=now - RESERVATION_TTL
        )
        return _ids(rows.order_by("updated_at", "id").values_list("couple_id", "id"))

    def never_attached(self, now: datetime) -> list[tuple[CoupleId, MediaId]]:
        rows = MediaAssetRow.unscoped.filter(
            status=MediaStatus.READY, attached_at__isnull=True, ready_at__lte=now - ATTACH_GRACE
        )
        return _ids(rows.order_by("ready_at", "id").values_list("couple_id", "id"))

    def validation_to_retry(self, now: datetime) -> list[tuple[CoupleId, MediaId]]:
        rows = MediaAssetRow.unscoped.filter(
            status=MediaStatus.PENDING,
            completed_at__lte=now - VALIDATION_RETRY_AFTER,
            completed_at__gt=now - VALIDATION_GIVE_UP_AFTER,
        )
        return _ids(rows.order_by("completed_at", "id").values_list("couple_id", "id"))

    def validation_overdue(self, now: datetime) -> list[tuple[CoupleId, MediaId]]:
        rows = MediaAssetRow.unscoped.filter(
            status=MediaStatus.PENDING, completed_at__lte=now - VALIDATION_GIVE_UP_AFTER
        )
        return _ids(rows.order_by("completed_at", "id").values_list("couple_id", "id"))


def _ids(rows: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> list[tuple[CoupleId, MediaId]]:
    return [(CoupleId(couple_id), MediaId(media_id)) for couple_id, media_id in rows]
