"""One asset with its status, for both partners (ADR-007 §5, DEC-067, REQ-F-SYNC-10)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.media.application.ports import MediaAssetRepository
from cherrylove.media.domain.asset import MediaAsset
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class GetAsset:
    assets: MediaAssetRepository

    def execute(self, actor: Actor, media_id: uuid.UUID) -> MediaAsset:
        asset = self.assets.get(actor.couple_id, MediaId(media_id))
        if asset is None:
            raise NotFound
        return asset
