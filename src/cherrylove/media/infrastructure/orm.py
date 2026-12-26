"""Media ORM models (DATA-001, DEC-078). The membership FK lives in migration 0002."""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models

from cherrylove.media.domain.asset import MediaKind, MediaStatus
from cherrylove.shared.infrastructure.scoping import CoupleScopedManager


class MediaAsset(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    couple_id = models.UUIDField()
    owner_id = models.UUIDField()
    kind = models.CharField(max_length=10)
    status = models.CharField(max_length=10)
    declared_content_type = models.CharField(max_length=100)
    declared_size = models.BigIntegerField()
    stored_bytes = models.BigIntegerField(null=True, blank=True)
    variants = models.JSONField(default=list)
    rejection_code = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001 - null = not rejected
    # Set by the domain entity, so no auto_now: the row must say what the entity says.
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    attached_at = models.DateTimeField(null=True, blank=True)

    objects = CoupleScopedManager["MediaAsset"]()
    unscoped = models.Manager["MediaAsset"]()

    class Meta:
        app_label = "media"
        db_table = "media_asset"
        base_manager_name = "unscoped"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(kind__in=[kind.value for kind in MediaKind]), name="media_asset_kind"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=[status.value for status in MediaStatus]), name="media_asset_status"
            ),
        ]
        indexes: ClassVar = [models.Index(fields=["couple_id", "status"], name="media_asset_couple_status_idx")]

    def __str__(self) -> str:
        return str(self.id)


class MediaStorage(models.Model):
    """One row per couple (ADR-007 §4)."""

    # Lazy reference: media never imports the identity module (ADR-001 §3).
    couple = models.OneToOneField("identity.Couple", primary_key=True, on_delete=models.PROTECT, related_name="+")
    used_bytes = models.BigIntegerField(db_default=0)
    reserved_bytes = models.BigIntegerField(db_default=0)
    # Per-couple override; null means the backoffice default (REQ-F-ADM-05).
    limit_bytes = models.BigIntegerField(null=True, blank=True)

    objects = CoupleScopedManager["MediaStorage"]()
    unscoped = models.Manager["MediaStorage"]()

    class Meta:
        app_label = "media"
        db_table = "media_storage"
        base_manager_name = "unscoped"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(used_bytes__gte=0, reserved_bytes__gte=0), name="media_storage_not_negative"
            ),
        ]

    def __str__(self) -> str:
        return str(self.pk)
