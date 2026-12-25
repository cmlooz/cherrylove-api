import uuid

import django.db.models.manager
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("shared", "0001_app_role_default_privileges"),
        # The unique (couple_id, user_id) that 0002 references.
        ("identity", "0002_couple_membership"),
    ]

    operations = [
        migrations.CreateModel(
            name="Memory",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ("couple_id", models.UUIDField()),
                ("author_id", models.UUIDField()),
                ("memory_date", models.DateField()),
                ("media_kind", models.TextField()),
                ("media_id", models.UUIDField(blank=True, null=True)),
                ("external_url", models.TextField(blank=True, null=True)),
                ("description_enc", models.BinaryField(blank=True, null=True)),
                ("song_id", models.UUIDField(blank=True, null=True)),
                ("place_id", models.UUIDField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField()),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "memories_memory",
                "base_manager_name": "unscoped",
                "indexes": [
                    models.Index(fields=["couple_id", "memory_date", "id"], name="memories_memory_gallery_idx"),
                    models.Index(fields=["couple_id", "song_id"], name="memories_memory_cpl_song_idx"),
                    models.Index(fields=["couple_id", "place_id"], name="memories_memory_cpl_place_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("media_kind__in", ["photo", "video"])),
                        name="memories_memory_media_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("external_url__isnull", True), ("media_id__isnull", False)),
                            models.Q(("external_url__isnull", False), ("media_id__isnull", True)),
                            _connector="OR",
                        ),
                        name="memories_memory_one_source",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("external_url__isnull", True),
                            ("external_url__startswith", "https://"),
                            _connector="OR",
                        ),
                        name="memories_memory_url_https",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
        migrations.CreateModel(
            name="Place",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ("couple_id", models.UUIDField()),
                ("author_id", models.UUIDField()),
                ("name", models.TextField()),
                ("latitude", models.DecimalField(decimal_places=6, max_digits=9)),
                ("longitude", models.DecimalField(decimal_places=6, max_digits=9)),
                ("description_enc", models.BinaryField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField()),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "memories_place",
                "base_manager_name": "unscoped",
                "indexes": [
                    models.Index(
                        condition=models.Q(("deleted_at__isnull", True)),
                        fields=["couple_id", "id"],
                        name="memories_place_couple_live_idx",
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("latitude__gte", -90), ("latitude__lte", 90)),
                        name="memories_place_latitude_range",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("longitude__gte", -180), ("longitude__lte", 180)),
                        name="memories_place_longitude_range",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
        migrations.CreateModel(
            name="Song",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ("couple_id", models.UUIDField()),
                ("author_id", models.UUIDField()),
                ("title", models.TextField()),
                ("source_type", models.TextField()),
                ("media_id", models.UUIDField(blank=True, null=True)),
                ("url", models.TextField(blank=True, null=True)),
                ("provider_ref", models.TextField(blank=True, null=True)),
                ("note_enc", models.BinaryField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField()),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "memories_song",
                "base_manager_name": "unscoped",
                "indexes": [
                    models.Index(
                        condition=models.Q(("deleted_at__isnull", True)),
                        fields=["couple_id", "id"],
                        name="memories_song_couple_live_idx",
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("source_type__in", ["upload", "audio_url", "spotify", "youtube"])),
                        name="memories_song_source_type",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("source_type", "upload"), _negated=True),
                            models.Q(
                                ("media_id__isnull", False), ("provider_ref__isnull", True), ("url__isnull", True)
                            ),
                            _connector="OR",
                        ),
                        name="memories_song_upload_source",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("source_type", "audio_url"), _negated=True),
                            models.Q(
                                ("media_id__isnull", True), ("provider_ref__isnull", True), ("url__isnull", False)
                            ),
                            _connector="OR",
                        ),
                        name="memories_song_audio_url_source",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("source_type", "spotify"), _negated=True),
                            models.Q(
                                ("media_id__isnull", True), ("provider_ref__isnull", False), ("url__isnull", True)
                            ),
                            _connector="OR",
                        ),
                        name="memories_song_spotify_source",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("source_type", "youtube"), _negated=True),
                            models.Q(
                                ("media_id__isnull", True), ("provider_ref__isnull", False), ("url__isnull", True)
                            ),
                            _connector="OR",
                        ),
                        name="memories_song_youtube_source",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("url__isnull", True), ("url__startswith", "https://"), _connector="OR"),
                        name="memories_song_url_https",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
    ]
