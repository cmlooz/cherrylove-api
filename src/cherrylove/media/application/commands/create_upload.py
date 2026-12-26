"""Reserve quota and issue a presigned POST (REQ-F-MEM-09/10, DEC-020, DEC-065, ADR-007 §2/§4).

Repeating the call for the same pending upload only issues a new POST. Lock order: asset, then storage.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from cherrylove.backoffice.application.public import MediaLimits
from cherrylove.media.application.audit import recording_rejections, upload_started
from cherrylove.media.application.ports import (
    MediaAssetRepository,
    MediaStorageRepository,
    ObjectStorage,
    PresignedPost,
)
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus
from cherrylove.media.domain.errors import FileTooLarge, MediaIdTaken
from cherrylove.media.domain.keys import MediaId, quarantine_key
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.unit_of_work import UnitOfWork
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock

UPLOAD_TTL = timedelta(minutes=15)


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateUploadCommand:
    actor: Actor
    media_id: uuid.UUID
    kind: MediaKind
    content_type: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class CreatedUpload:
    post: PresignedPost
    expires_at: datetime


def _size_limit(limits: MediaLimits, kind: MediaKind) -> int:
    """Avatars use the photo limit (DEC-068)."""
    match kind:
        case MediaKind.PHOTO | MediaKind.AVATAR:
            return limits.photo_bytes
        case MediaKind.VIDEO:
            return limits.video_bytes
        case MediaKind.AUDIO:
            return limits.audio_bytes


def _is_repeat(current: MediaAsset, declared: MediaAsset) -> bool:
    return (
        current.owner_id == declared.owner_id
        and current.status is MediaStatus.PENDING
        and current.completed_at is None
        and current.kind is declared.kind
        and current.declared_content_type == declared.declared_content_type
        and current.declared_size == declared.declared_size
    )


@dataclass(frozen=True, slots=True)
class CreateUpload:
    uow: UnitOfWork
    clock: Clock
    assets: MediaAssetRepository
    quotas: MediaStorageRepository
    storage: ObjectStorage
    limits: Callable[[], MediaLimits]
    audit: AuditLog

    def execute(self, command: CreateUploadCommand) -> CreatedUpload:
        actor = command.actor
        media_id = MediaId.parse(command.media_id, self.clock, pointer="/media_id")
        now = self.clock.now()
        declared = MediaAsset.start(
            id=media_id,
            couple_id=actor.couple_id,
            owner_id=actor.user_id,
            kind=command.kind,
            content_type=command.content_type,
            size_bytes=command.size_bytes,
            now=now,
        )
        with recording_rejections(self.audit, actor, media_id.value, "media.upload_started"), self.uow.atomic():
            self._reserve_or_reissue(actor, declared, now)
        post = self.storage.presign_post(
            quarantine_key(actor.couple_id, media_id),
            content_type=declared.declared_content_type,
            size_bytes=declared.declared_size,
            expires_in=UPLOAD_TTL,
        )
        return CreatedUpload(post, expires_at=now + UPLOAD_TTL)

    def _reserve_or_reissue(self, actor: Actor, declared: MediaAsset, now: datetime) -> None:
        current = self.assets.get_for_update(actor.couple_id, declared.id)
        if current is None:
            if self.assets.add(declared):
                self._reserve(declared)
                self.audit.record(upload_started(actor, declared))
                return
            # A parallel request of the same owner may have won; otherwise the ID is another couple's.
            current = self.assets.get_for_update(actor.couple_id, declared.id)
        if current is None or not _is_repeat(current, declared):
            raise MediaIdTaken
        self.assets.save(current.reissue(now=now))

    def _reserve(self, asset: MediaAsset) -> None:
        limit = _size_limit(self.limits(), asset.kind)
        if asset.declared_size > limit:
            raise FileTooLarge(limit_bytes=limit)
        quota = self.quotas.get_for_update(asset.couple_id)
        self.quotas.save(quota.reserve(asset.declared_size))
