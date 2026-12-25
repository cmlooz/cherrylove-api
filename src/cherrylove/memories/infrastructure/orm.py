"""Memories ORM models (DATA-001 §4, DEC-078, DEC-086). The composite FKs live in migration 0002."""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models

from cherrylove.shared.infrastructure.scoping import CoupleScopedManager


class Place(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    couple_id = models.UUIDField()
    author_id = models.UUIDField()
    name = models.TextField()
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    description_enc = models.BinaryField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    # Set by the domain entity, so no auto_now: the row must say what the entity says.
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = CoupleScopedManager["Place"]()
    unscoped = models.Manager["Place"]()

    class Meta:
        app_label = "memories"
        db_table = "memories_place"
        base_manager_name = "unscoped"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90), name="memories_place_latitude_range"
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180), name="memories_place_longitude_range"
            ),
        ]
        indexes: ClassVar = [
            models.Index(
                fields=["couple_id", "id"],
                condition=models.Q(deleted_at__isnull=True),
                name="memories_place_couple_live_idx",
            ),
        ]

    def __str__(self) -> str:
        return str(self.id)


class Song(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    couple_id = models.UUIDField()
    author_id = models.UUIDField()
    title = models.TextField()
    source_type = models.TextField()
    media_id = models.UUIDField(null=True, blank=True)
    url = models.TextField(null=True, blank=True)  # noqa: DJ001 - null = not this source
    provider_ref = models.TextField(null=True, blank=True)  # noqa: DJ001 - null = not this source
    note_enc = models.BinaryField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    # Set by the domain entity, so no auto_now: the row must say what the entity says.
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = CoupleScopedManager["Song"]()
    unscoped = models.Manager["Song"]()

    class Meta:
        app_label = "memories"
        db_table = "memories_song"
        base_manager_name = "unscoped"
        # IS [NOT] NULL is never NULL, so an illegal row cannot slip through a CHECK.
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(source_type__in=["upload", "audio_url", "spotify", "youtube"]),
                name="memories_song_source_type",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_type="upload")
                | models.Q(media_id__isnull=False, url__isnull=True, provider_ref__isnull=True),
                name="memories_song_upload_source",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_type="audio_url")
                | models.Q(media_id__isnull=True, url__isnull=False, provider_ref__isnull=True),
                name="memories_song_audio_url_source",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_type="spotify")
                | models.Q(media_id__isnull=True, url__isnull=True, provider_ref__isnull=False),
                name="memories_song_spotify_source",
            ),
            models.CheckConstraint(
                condition=~models.Q(source_type="youtube")
                | models.Q(media_id__isnull=True, url__isnull=True, provider_ref__isnull=False),
                name="memories_song_youtube_source",
            ),
            models.CheckConstraint(
                condition=models.Q(url__isnull=True) | models.Q(url__startswith="https://"),
                name="memories_song_url_https",
            ),
        ]
        indexes: ClassVar = [
            models.Index(
                fields=["couple_id", "id"],
                condition=models.Q(deleted_at__isnull=True),
                name="memories_song_couple_live_idx",
            ),
        ]

    def __str__(self) -> str:
        return str(self.id)


class Memory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    couple_id = models.UUIDField()
    author_id = models.UUIDField()
    memory_date = models.DateField()
    media_kind = models.TextField()
    media_id = models.UUIDField(null=True, blank=True)
    external_url = models.TextField(null=True, blank=True)  # noqa: DJ001 - null = stored media
    description_enc = models.BinaryField(null=True, blank=True)
    # Plain columns: the FKs include couple_id, which a ForeignKey cannot express.
    song_id = models.UUIDField(null=True, blank=True)
    place_id = models.UUIDField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    # Set by the domain entity, so no auto_now: the row must say what the entity says.
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = CoupleScopedManager["Memory"]()
    unscoped = models.Manager["Memory"]()

    class Meta:
        app_label = "memories"
        db_table = "memories_memory"
        base_manager_name = "unscoped"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(media_kind__in=["photo", "video"]), name="memories_memory_media_kind"
            ),
            models.CheckConstraint(
                condition=models.Q(media_id__isnull=False, external_url__isnull=True)
                | models.Q(media_id__isnull=True, external_url__isnull=False),
                name="memories_memory_one_source",
            ),
            models.CheckConstraint(
                condition=models.Q(external_url__isnull=True) | models.Q(external_url__startswith="https://"),
                name="memories_memory_url_https",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["couple_id", "memory_date", "id"], name="memories_memory_gallery_idx"),
            models.Index(fields=["couple_id", "song_id"], name="memories_memory_cpl_song_idx"),
            models.Index(fields=["couple_id", "place_id"], name="memories_memory_cpl_place_idx"),
        ]

    def __str__(self) -> str:
        return str(self.id)
