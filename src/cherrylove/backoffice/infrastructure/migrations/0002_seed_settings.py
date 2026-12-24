"""Seeds the DEC-020 quota defaults and the audit retention (ADR-007 §4, ADR-008 §5)."""

from __future__ import annotations

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

# Literal on purpose: a migration must not change when the domain defaults do.
SEED = {
    "media.couple_quota_bytes": 5_368_709_120,
    "media.photo_max_bytes": 20_971_520,
    "media.video_max_bytes": 209_715_200,
    "media.audio_max_bytes": 31_457_280,
    "audit.retention_months": 12,
}


def seed_settings(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    setting = apps.get_model("backoffice", "BackofficeSetting")
    rows = setting.objects.using(schema_editor.connection.alias)
    for key, value in SEED.items():
        # A value already there was chosen by someone: never overwrite it.
        rows.get_or_create(key=key, defaults={"value": value})


class Migration(migrations.Migration):
    dependencies = [("backoffice", "0001_initial")]

    operations = [migrations.RunPython(seed_settings, migrations.RunPython.noop)]
