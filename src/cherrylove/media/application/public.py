"""Media facade for other modules (ADR-001 §3): the only door into `media`.

Call it inside your own transaction, after locking your entity: it joins that transaction and opens none.
The media app registers its factories at startup (`MediaConfig.ready`), so this layer never imports media
infrastructure.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Mapping

from cherrylove.media.application.commands.attach_detach import AttachMedia, DetachMedia
from cherrylove.media.domain.asset import MediaKind
from cherrylove.media.domain.errors import MediaRejected
from cherrylove.shared.domain.actor import Actor

__all__ = ["MediaKind", "MediaRejected", "attach", "detach", "register_media_facade"]

_attach_factory: Callable[[], AttachMedia] | None = None
_detach_factory: Callable[[], DetachMedia] | None = None


def register_media_facade(*, attach: Callable[[], AttachMedia], detach: Callable[[], DetachMedia]) -> None:
    global _attach_factory, _detach_factory
    _attach_factory, _detach_factory = attach, detach


def attach(actor: Actor, refs: Mapping[str, uuid.UUID], *, kinds: Collection[MediaKind]) -> None:
    """Attach the actor's files, `refs` being JSON pointer to media ID (DEC-065, DEC-070).

    Stops at the first reference that cannot be attached. It raises `MediaRejected` (409) if that file is the
    actor's own, of an accepted kind, not yet used and rejected by the validation (DEC-080), and
    `FieldError(pointer, "invalid_media")` otherwise.
    """
    if _attach_factory is None:
        raise RuntimeError("the media app is not ready: no AttachMedia registered")
    _attach_factory().execute(actor, refs, kinds=kinds)


def detach(actor: Actor, media_ids: Collection[uuid.UUID]) -> None:
    """Delete the couple's files the caller no longer uses; the caller authorises the actor (DEC-066)."""
    if _detach_factory is None:
        raise RuntimeError("the media app is not ready: no DetachMedia registered")
    _detach_factory().execute(actor, media_ids)
