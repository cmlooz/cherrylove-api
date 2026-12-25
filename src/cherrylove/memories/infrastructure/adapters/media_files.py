"""The audio file of a song, attached and detached through the media facade (ADR-001 §3, ADR-007 §6)."""

from __future__ import annotations

import uuid

from cherrylove.media.application import public as media
from cherrylove.shared.domain.actor import Actor


class MediaFilesViaFacade:
    def attach_audio(self, actor: Actor, media_id: uuid.UUID) -> None:
        # `MediaRejected` goes through: the contract of the song PUT declares the 409.
        media.attach(actor, {"/source/media_id": media_id}, kinds={media.MediaKind.AUDIO})

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        media.detach(actor, [media_id])
