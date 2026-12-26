import uuid

import django.db.models.deletion
import django.db.models.manager
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("shared", "0001_app_role_default_privileges"),
        # The couple, and the unique (couple_id, user_id) that 0002 references.
        ("identity", "0002_couple_membership"),
    ]

    operations = [
        migrations.CreateModel(
            name="MediaAsset",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ("couple_id", models.UUIDField()),
                ("owner_id", models.UUIDField()),
                ("kind", models.CharField(max_length=10)),
                ("status", models.CharField(max_length=10)),
                ("declared_content_type", models.CharField(max_length=100)),
                ("declared_size", models.BigIntegerField()),
                ("stored_bytes", models.BigIntegerField(blank=True, null=True)),
                ("variants", models.JSONField(default=list)),
                ("rejection_code", models.CharField(blank=True, max_length=20, null=True)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField()),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("ready_at", models.DateTimeField(blank=True, null=True)),
                ("attached_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "media_asset",
                "base_manager_name": "unscoped",
                "indexes": [models.Index(fields=["couple_id", "status"], name="media_asset_couple_status_idx")],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("kind__in", ["photo", "video", "audio", "avatar"])),
                        name="media_asset_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("status__in", ["pending", "ready", "rejected", "deleted"])),
                        name="media_asset_status",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
        migrations.CreateModel(
            name="MediaStorage",
            fields=[
                (
                    "couple",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        primary_key=True,
                        related_name="+",
                        serialize=False,
                        to="identity.couple",
                    ),
                ),
                ("used_bytes", models.BigIntegerField(db_default=0)),
                ("reserved_bytes", models.BigIntegerField(db_default=0)),
                ("limit_bytes", models.BigIntegerField(blank=True, null=True)),
            ],
            options={
                "db_table": "media_storage",
                "base_manager_name": "unscoped",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("reserved_bytes__gte", 0), ("used_bytes__gte", 0)),
                        name="media_storage_not_negative",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
    ]
