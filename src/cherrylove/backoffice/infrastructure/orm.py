"""Backoffice ORM model (DATA-001 §4)."""

from __future__ import annotations

from django.db import models


class BackofficeSetting(models.Model):
    key = models.TextField(primary_key=True)
    value = models.JSONField()

    class Meta:
        app_label = "backoffice"
        db_table = "backoffice_setting"

    def __str__(self) -> str:
        return self.key
