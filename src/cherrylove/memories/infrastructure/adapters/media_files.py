"""The files of songs and memories, attached and detached through the media facade (ADR-001 §3, ADR-007 §6)."""

from __future__ import annotations

import uuid

from cherrylove.media.application import public as media
from cherrylove.memories.domain.memory import MediaKind
from cherrylove.shared.domain.actor import Actor


class MediaFilesViaFacade:
    def attach_audio(self, actor: Actor, media_id: uuid.UUID) -> None:
        # `MediaRejected` goes through: the contract of the song PUT declares the 409.
        media.attach(actor, {"/source/media_id": media_id}, kinds={media.MediaKind.AUDIO})

    def attach_memory(self, actor: Actor, media_id: uuid.UUID, kind: MediaKind) -> None:
        media.attach(actor, {"/media_id": media_id}, kinds={media.MediaKind(kind.value)})

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        media.detach(actor, [media_id])
