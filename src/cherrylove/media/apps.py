from __future__ import annotations

from django.apps import AppConfig


class MediaConfig(AppConfig):
    name = "cherrylove.media"
    label = "media"

    def ready(self) -> None:
        from cherrylove.media.interfaces import jobs  # noqa: F401, PLC0415 - registers job handlers
