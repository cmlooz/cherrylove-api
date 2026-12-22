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
            name="Card",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ("couple_id", models.UUIDField()),
                ("author_id", models.UUIDField()),
                ("body_enc", models.BinaryField()),
                ("publish_at", models.DateTimeField()),
                ("published_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField()),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "cards_card",
                "base_manager_name": "unscoped",
                "indexes": [
                    models.Index(fields=["couple_id", "published_at"], name="cards_card_couple_pub_idx"),
                    models.Index(fields=["couple_id", "author_id", "publish_at"], name="cards_card_couple_author_idx"),
                    models.Index(
                        condition=models.Q(("deleted_at__isnull", True), ("published_at__isnull", True)),
                        fields=["publish_at"],
                        name="cards_card_publish_due_idx",
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            ("published_at__isnull", True),
                            ("published_at__gte", models.F("publish_at")),
                            _connector="OR",
                        ),
                        name="cards_card_published_after_due",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("unscoped", django.db.models.manager.Manager()),
            ],
        ),
    ]
