"""Composition root of the media module (ADR-002 §1): plain constructors, no DI library."""

from __future__ import annotations

from functools import cache

from django.conf import settings

from cherrylove.audit.application.public import audit_log
from cherrylove.backoffice.application.public import media_limits
from cherrylove.media.application.commands.attach_detach import AttachMedia, DetachMedia
from cherrylove.media.application.commands.clean_up import (
    DeleteNeverAttached,
    GiveUpValidation,
    ReleaseStaleReservations,
    RetryValidation,
)
from cherrylove.media.application.commands.complete_upload import CompleteUpload
from cherrylove.media.application.commands.create_upload import CreateUpload
from cherrylove.media.application.commands.delete_assets import DeleteAssets
from cherrylove.media.application.commands.delete_objects import DeleteObjects, DeleteQuarantine
from cherrylove.media.application.commands.validate_asset import ValidateAsset
from cherrylove.media.application.ports import ObjectStorage
from cherrylove.media.application.queries.assets import GetAsset
from cherrylove.media.application.queries.signed_urls import CreateSignedUrls
from cherrylove.media.domain.asset import MediaKind
from cherrylove.media.infrastructure.due_media import DjangoDueMedia
from cherrylove.media.infrastructure.inspection.audio_video import FfmpegInspector
from cherrylove.media.infrastructure.inspection.images import PillowInspector
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository, DjangoMediaStorageRepository
from cherrylove.media.infrastructure.storage.s3 import S3ObjectStorage
from cherrylove.shared.infrastructure.clock import SystemClock
from cherrylove.shared.infrastructure.django_job_queue import DjangoJobQueue
from cherrylove.shared.infrastructure.django_unit_of_work import DjangoUnitOfWork
from cherrylove.sync.application.public import change_recorder


@cache
def object_storage() -> ObjectStorage:
    """One per process, so its clients (and connection pools) are reused."""
    return S3ObjectStorage(
        endpoint=settings.S3_ENDPOINT,
        public_endpoint=settings.S3_PUBLIC_ENDPOINT,
        region=settings.S3_REGION,
        bucket=settings.S3_BUCKET,
        access_key=settings.S3_ACCESS_KEY,
        secret_key=settings.S3_SECRET_KEY,
    )


def create_upload() -> CreateUpload:
    return CreateUpload(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoMediaAssetRepository(),
        DjangoMediaStorageRepository(),
        object_storage(),
        media_limits,
        audit_log(),
    )


def complete_upload() -> CompleteUpload:
    return CompleteUpload(
        DjangoUnitOfWork(), SystemClock(), DjangoMediaAssetRepository(), DjangoJobQueue(), audit_log()
    )


def get_asset() -> GetAsset:
    return GetAsset(DjangoMediaAssetRepository())


def create_signed_urls() -> CreateSignedUrls:
    return CreateSignedUrls(SystemClock(), DjangoMediaAssetRepository(), object_storage())


def validate_asset() -> ValidateAsset:
    images = PillowInspector()
    audio_video = FfmpegInspector()
    return ValidateAsset(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoMediaAssetRepository(),
        DjangoMediaStorageRepository(),
        object_storage(),
        change_recorder(),
        audit_log(),
        DjangoJobQueue(),
        {
            MediaKind.PHOTO: images,
            MediaKind.AVATAR: images,
            MediaKind.VIDEO: audio_video,
            MediaKind.AUDIO: audio_video,
        },
    )


def delete_quarantine() -> DeleteQuarantine:
    return DeleteQuarantine(DjangoMediaAssetRepository(), object_storage())


def delete_objects() -> DeleteObjects:
    return DeleteObjects(DjangoMediaAssetRepository(), object_storage())


def _delete_assets() -> DeleteAssets:
    return DeleteAssets(
        DjangoMediaAssetRepository(),
        DjangoMediaStorageRepository(),
        change_recorder(),
        audit_log(),
        DjangoJobQueue(),
    )


def attach_media() -> AttachMedia:
    return AttachMedia(SystemClock(), DjangoMediaAssetRepository())


def detach_media() -> DetachMedia:
    return DetachMedia(SystemClock(), _delete_assets())


def release_stale_reservations() -> ReleaseStaleReservations:
    return ReleaseStaleReservations(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoDueMedia(),
        DjangoMediaAssetRepository(),
        DjangoMediaStorageRepository(),
        DjangoJobQueue(),
        audit_log(),
    )


def delete_never_attached() -> DeleteNeverAttached:
    return DeleteNeverAttached(DjangoUnitOfWork(), SystemClock(), DjangoDueMedia(), _delete_assets())


def retry_validation() -> RetryValidation:
    return RetryValidation(
        DjangoUnitOfWork(), SystemClock(), DjangoDueMedia(), DjangoMediaAssetRepository(), DjangoJobQueue()
    )


def give_up_validation() -> GiveUpValidation:
    return GiveUpValidation(DjangoUnitOfWork(), SystemClock(), DjangoDueMedia(), _delete_assets())
