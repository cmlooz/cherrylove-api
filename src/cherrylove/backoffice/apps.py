from __future__ import annotations

from django.apps import AppConfig


class BackofficeConfig(AppConfig):
    name = "cherrylove.backoffice"
    label = "backoffice"

    def ready(self) -> None:
        # Composition root: other modules read settings through backoffice.application.public (ADR-001 §3).
        from cherrylove.backoffice.application.public import register_settings_reader  # noqa: PLC0415
        from cherrylove.backoffice.infrastructure.django_settings_reader import DjangoSettingsReader  # noqa: PLC0415

        register_settings_reader(DjangoSettingsReader())
