"""Attach files to an entity of another module, and detach them (ADR-007 §1, DEC-065, DEC-070).

Both run inside the caller's transaction, after it locked its own entity, and lock all their assets with one
query ordered by ID. Lock order: owner entity, asset, storage, sync.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from cherrylove.media.application.commands.delete_assets import DeleteAssets
from cherrylove.media.application.ports import MediaAssetRepository
from cherrylove.media.domain.asset import MediaKind, MediaStatus
from cherrylove.media.domain.errors import MediaRejected
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.errors import FieldError


@dataclass(frozen=True, slots=True)
class AttachMedia:
    clock: Clock
    assets: MediaAssetRepository

    def execute(self, actor: Actor, refs: Mapping[str, uuid.UUID], *, kinds: Collection[MediaKind]) -> None:
        """`refs` maps the JSON pointer of each reference to its media ID. All are attached, or none.

        The actor's own file that failed validation raises `MediaRejected` (DEC-080, ADR-007 §3); any other
        refusal is `FieldError(pointer, "invalid_media")`.
        """
        found = {
            asset.id: asset
            for asset in self.assets.get_many_for_update(actor.couple_id, [MediaId(raw) for raw in refs.values()])
        }
        now = self.clock.now()
        attached = []
        for pointer, raw in refs.items():
            # Popped, so a second reference to the same file is refused.
            asset = found.pop(MediaId(raw), None)
            if (
                asset is None
                or asset.owner_id != actor.user_id
                or asset.kind not in kinds
                or asset.attached_at is not None
            ):
                # One answer for all of these, so nothing about a file the actor may not attach leaks.
                raise FieldError(pointer, "invalid_media")
            if asset.status is MediaStatus.REJECTED:
                raise MediaRejected(rejection_code=asset.rejection_code)
            if not asset.is_attachable:
                raise FieldError(pointer, "invalid_media")
            attached.append(asset.attach(now=now))
        for asset in attached:
            self.assets.save(asset)


@dataclass(frozen=True, slots=True)
class DetachMedia:
    clock: Clock
    deletion: DeleteAssets

    def execute(self, actor: Actor, media_ids: Collection[uuid.UUID]) -> None:
        """The caller authorises: the owner is not checked. Missing and deleted files are ignored."""
        locked = self.deletion.assets.get_many_for_update(actor.couple_id, [MediaId(raw) for raw in media_ids])
        live = [asset for asset in locked if asset.status is not MediaStatus.DELETED]
        self.deletion.execute(live, actor=actor, now=self.clock.now())
