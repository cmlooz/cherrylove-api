from __future__ import annotations

from django.apps import AppConfig


class IdentityConfig(AppConfig):
    name = "cherrylove.identity"
    label = "identity"

    def ready(self) -> None:
        # Composition root: other modules reach identity only through application.public (ADR-001 §3).
        from cherrylove.identity.application.public import register_couple_timezone_reader  # noqa: PLC0415
        from cherrylove.identity.infrastructure.queries import DjangoCoupleTimezoneReader  # noqa: PLC0415
        from cherrylove.identity.interfaces import jobs  # noqa: F401, PLC0415 - registers job handlers
        from cherrylove.identity.interfaces.http import authentication  # noqa: F401, PLC0415 - OpenAPI scheme

        register_couple_timezone_reader(DjangoCoupleTimezoneReader())
