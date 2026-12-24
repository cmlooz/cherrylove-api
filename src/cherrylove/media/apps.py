from __future__ import annotations

from django.apps import AppConfig


class MediaConfig(AppConfig):
    name = "cherrylove.media"
    label = "media"

    def ready(self) -> None:
        from cherrylove.media import wiring  # noqa: PLC0415
        from cherrylove.media.application.public import register_media_facade  # noqa: PLC0415
        from cherrylove.media.interfaces import jobs  # noqa: F401, PLC0415 - registers job handlers

        # Factories, not built objects: the sync and audit facades may not be registered yet.
        register_media_facade(attach=wiring.attach_media, detach=wiring.detach_media)
