"""The avatar file of a user, attached and detached through the media facade (ADR-001 §3)."""

from __future__ import annotations

import uuid

from cherrylove.media.application import public as media
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import FieldError


class AvatarsViaFacade:
    def attach(self, actor: Actor, media_id: uuid.UUID) -> None:
        try:
            media.attach(actor, {"/avatar_media_id": media_id}, kinds={media.MediaKind.AVATAR})
        except media.MediaRejected:
            # The contract of `PATCH /me` declares no 409.
            raise FieldError("/avatar_media_id", "invalid_media") from None

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        media.detach(actor, [media_id])
