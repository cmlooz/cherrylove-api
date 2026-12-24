"""The avatar file of a user, attached and detached through the media facade (ADR-001 §3)."""

from __future__ import annotations

import uuid

from cherrylove.media.application import public as media
from cherrylove.shared.domain.actor import Actor


class AvatarsViaFacade:
    def attach(self, actor: Actor, media_id: uuid.UUID) -> None:
        media.attach(actor, {"/avatar_media_id": media_id}, kinds={media.MediaKind.AVATAR})

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        media.detach(actor, [media_id])
