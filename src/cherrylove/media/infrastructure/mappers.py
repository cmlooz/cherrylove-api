"""Row <-> entity mapping of media assets."""

from __future__ import annotations

from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.shared.domain.ids import CoupleId, UserId


def to_domain(row: MediaAssetRow) -> MediaAsset:
    return MediaAsset(
        id=MediaId(row.id),
        couple_id=CoupleId(row.couple_id),
        owner_id=UserId(row.owner_id),
        kind=MediaKind(row.kind),
        status=MediaStatus(row.status),
        declared_content_type=row.declared_content_type,
        declared_size=row.declared_size,
        stored_bytes=row.stored_bytes,
        variants=tuple(Variant(name) for name in row.variants),
        rejection_code=None if row.rejection_code is None else RejectionCode(row.rejection_code),
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
        ready_at=row.ready_at,
        attached_at=row.attached_at,
    )


def to_columns(asset: MediaAsset) -> dict[str, object]:
    return {
        "id": asset.id.value,
        "couple_id": asset.couple_id.value,
        "owner_id": asset.owner_id.value,
        "kind": asset.kind.value,
        "status": asset.status.value,
        "declared_content_type": asset.declared_content_type,
        "declared_size": asset.declared_size,
        "stored_bytes": asset.stored_bytes,
        "variants": [variant.value for variant in asset.variants],
        "rejection_code": None if asset.rejection_code is None else asset.rejection_code.value,
        "created_at": asset.created_at,
        "updated_at": asset.updated_at,
        "completed_at": asset.completed_at,
        "ready_at": asset.ready_at,
        "attached_at": asset.attached_at,
    }
