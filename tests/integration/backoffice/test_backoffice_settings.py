"""`backoffice_setting`: seed and typed reads (IMPL-API-001 F4.2; REQ-F-ADM-05, DEC-020)."""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace
from typing import cast

import pytest
from django.apps import apps
from django.db import connection
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps
from pytest_django import DjangoAssertNumQueries

from cherrylove.backoffice.application.public import MediaLimits, audit_retention_months, media_limits
from cherrylove.backoffice.infrastructure.orm import BackofficeSetting

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SEEDED = {
    "media.couple_quota_bytes": 5_368_709_120,
    "media.photo_max_bytes": 20_971_520,
    "media.video_max_bytes": 209_715_200,
    "media.audio_max_bytes": 31_457_280,
    "audit.retention_months": 12,
}


def _seed() -> None:
    migration = import_module("cherrylove.backoffice.infrastructure.migrations.0002_seed_settings")
    schema_editor = cast("BaseDatabaseSchemaEditor", SimpleNamespace(connection=connection))
    migration.seed_settings(cast("StateApps", apps), schema_editor)


def _stored() -> dict[str, object]:
    return dict(BackofficeSetting.objects.values_list("key", "value"))


@pytest.mark.req("REQ-F-ADM-05")
def test_the_seed_writes_the_five_values_on_an_empty_table() -> None:
    BackofficeSetting.objects.all().delete()

    _seed()

    assert _stored() == SEEDED


@pytest.mark.req("REQ-F-ADM-05")
def test_seeding_again_keeps_a_changed_value() -> None:
    BackofficeSetting.objects.all().delete()
    _seed()
    BackofficeSetting.objects.filter(key="media.photo_max_bytes").update(value=1024)

    _seed()

    assert _stored() == SEEDED | {"media.photo_max_bytes": 1024}


@pytest.mark.req("REQ-F-ADM-05")
def test_changed_values_are_read() -> None:
    BackofficeSetting.objects.update_or_create(key="media.photo_max_bytes", defaults={"value": 1024})
    BackofficeSetting.objects.update_or_create(key="audit.retention_months", defaults={"value": 24})

    assert media_limits().photo_bytes == 1024
    assert audit_retention_months() == 24


@pytest.mark.req("REQ-F-ADM-05")
def test_a_missing_row_gives_the_default() -> None:
    BackofficeSetting.objects.filter(key="media.video_max_bytes").delete()

    assert media_limits().video_bytes == 209_715_200


@pytest.mark.req("REQ-F-ADM-05")
def test_the_limits_take_one_query(django_assert_num_queries: DjangoAssertNumQueries) -> None:
    BackofficeSetting.objects.all().delete()
    _seed()

    with django_assert_num_queries(1):
        limits = media_limits()

    assert limits == MediaLimits(5_368_709_120, 20_971_520, 209_715_200, 31_457_280)
