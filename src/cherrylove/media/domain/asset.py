"""The media asset aggregate (REQ-F-MEM-09, DEC-065, DEC-068, DEC-078, ADR-007 §1/§3)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from cherrylove.media.domain.errors import InvalidAssetTransition, MediaRejected
from cherrylove.media.domain.keys import MediaId, Variant
from cherrylove.shared.domain.errors import FieldError, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId


class MediaKind(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"
    AUDIO = "audio"
    AVATAR = "avatar"


class MediaStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    REJECTED = "rejected"
    DELETED = "deleted"


class RejectionCode(StrEnum):
    """Closed list (DEC-068)."""

    TYPE_MISMATCH = "type_mismatch"
    UNDECODABLE = "undecodable"
    SIZE_MISMATCH = "size_mismatch"
    OBJECT_MISSING = "object_missing"
    TOO_MANY_PIXELS = "too_many_pixels"


_IMAGES = frozenset({"image/jpeg", "image/png", "image/webp"})

CONTENT_TYPES: Mapping[MediaKind, frozenset[str]] = MappingProxyType(
    {
        MediaKind.PHOTO: _IMAGES,
        MediaKind.VIDEO: frozenset({"video/mp4", "video/quicktime"}),
        MediaKind.AUDIO: frozenset({"audio/mpeg", "audio/mp4"}),
        MediaKind.AVATAR: _IMAGES,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class MediaAsset:
    id: MediaId
    couple_id: CoupleId
    owner_id: UserId
    kind: MediaKind
    status: MediaStatus
    declared_content_type: str
    declared_size: int
    # Original plus variants, known once ready.
    stored_bytes: int | None
    variants: tuple[Variant, ...]
    rejection_code: RejectionCode | None
    created_at: datetime
    # When the last presigned POST was issued while pending: the reservation expires from here (DEC-065).
    updated_at: datetime
    completed_at: datetime | None
    ready_at: datetime | None
    attached_at: datetime | None

    @classmethod
    def start(  # noqa: PLR0913 - keyword-only, one per field the owner declares
        cls,
        *,
        id: MediaId,
        couple_id: CoupleId,
        owner_id: UserId,
        kind: MediaKind,
        content_type: str,
        size_bytes: int,
        now: datetime,
    ) -> MediaAsset:
        if content_type not in CONTENT_TYPES[kind]:
            raise FieldError("/content_type", "invalid_choice")
        return cls(
            id=id,
            couple_id=couple_id,
            owner_id=owner_id,
            kind=kind,
            status=MediaStatus.PENDING,
            declared_content_type=content_type,
            declared_size=size_bytes,
            stored_bytes=None,
            variants=(),
            rejection_code=None,
            created_at=now,
            updated_at=now,
            completed_at=None,
            ready_at=None,
            attached_at=None,
        )

    def reissue(self, *, now: datetime) -> MediaAsset:
        """A new presigned POST on the same reservation (DEC-065)."""
        if self.status is not MediaStatus.PENDING or self.completed_at is not None:
            raise InvalidAssetTransition
        return replace(self, updated_at=now)

    def complete(self, *, now: datetime) -> MediaAsset:
        """The client says the bytes are stored; repeating it changes nothing (DEC-065)."""
        if self.status is MediaStatus.REJECTED:
            raise MediaRejected(rejection_code=self.rejection_code)
        if self.status is MediaStatus.DELETED:
            raise NotFound
        if self.status is MediaStatus.READY or self.completed_at is not None:
            return self
        return replace(self, completed_at=now, updated_at=now)

    def mark_ready(self, *, stored_bytes: int, variants: tuple[Variant, ...], now: datetime) -> MediaAsset:
        self._require_pending()
        return replace(
            self,
            status=MediaStatus.READY,
            stored_bytes=stored_bytes,
            variants=variants,
            ready_at=now,
            updated_at=now,
        )

    def reject(self, code: RejectionCode, *, now: datetime) -> MediaAsset:
        self._require_pending()
        return replace(self, status=MediaStatus.REJECTED, rejection_code=code, updated_at=now)

    def delete(self, *, now: datetime) -> MediaAsset:
        if self.status is MediaStatus.DELETED:
            raise InvalidAssetTransition
        return replace(self, status=MediaStatus.DELETED, updated_at=now)

    def _require_pending(self) -> None:
        if self.status is not MediaStatus.PENDING:
            raise InvalidAssetTransition
