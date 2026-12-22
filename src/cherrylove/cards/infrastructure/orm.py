"""Cards ORM model (DATA-001 §4). The membership FK and the read-only trigger live in migration 0002."""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models

from cherrylove.shared.infrastructure.scoping import CoupleScopedManager


class Card(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    couple_id = models.UUIDField()
    author_id = models.UUIDField()
    body_enc = models.BinaryField()
    publish_at = models.DateTimeField()
    published_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    # Set by the domain entity, so no auto_now: the row must say what the entity says.
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = CoupleScopedManager["Card"]()
    unscoped = models.Manager["Card"]()

    class Meta:
        app_label = "cards"
        db_table = "cards_card"
        base_manager_name = "unscoped"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(published_at__isnull=True) | models.Q(published_at__gte=models.F("publish_at")),
                name="cards_card_published_after_due",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["couple_id", "published_at"], name="cards_card_couple_pub_idx"),
            models.Index(fields=["couple_id", "author_id", "publish_at"], name="cards_card_couple_author_idx"),
            models.Index(
                fields=["publish_at"],
                condition=models.Q(published_at__isnull=True, deleted_at__isnull=True),
                name="cards_card_publish_due_idx",
            ),
        ]

    def __str__(self) -> str:
        return str(self.id)
