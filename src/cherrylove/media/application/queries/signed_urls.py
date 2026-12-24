"""Batch of signed GET URLs (ADR-007 §5, DEC-067, REQ-N-PERF-02, REQ-N-SEC-06)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from cherrylove.media.application.ports import MediaAssetRepository, ObjectStorage
from cherrylove.media.domain.asset import MediaStatus
from cherrylove.media.domain.keys import MediaId, Variant, variant_key
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock

URL_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class UrlRequest:
    media_id: uuid.UUID
    variant: str


@dataclass(frozen=True, slots=True)
class SignedUrl:
    media_id: uuid.UUID
    variant: Variant
    url: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CreateSignedUrls:
    """What the couple cannot see or does not exist is left out, never an error."""

    clock: Clock
    assets: MediaAssetRepository
    storage: ObjectStorage

    def execute(self, actor: Actor, requests: Sequence[UrlRequest]) -> list[SignedUrl]:
        found = self.assets.get_many(actor.couple_id, {MediaId(request.media_id) for request in requests})
        ready = {asset.id.value: asset for asset in found if asset.status is MediaStatus.READY}
        # Read before signing, so the answer never promises more than the signature gives.
        expires_at = self.clock.now() + URL_LIFETIME
        urls: list[SignedUrl] = []
        for request in dict.fromkeys(requests):
            asset = ready.get(request.media_id)
            if asset is None:
                continue
            # The original is always stored; `asset.variants` lists only the derived ones.
            available = {variant.value: variant for variant in (Variant.ORIGINAL, *asset.variants)}
            variant = available.get(request.variant)
            if variant is None:
                continue
            key = variant_key(actor.couple_id, asset.id, variant)
            url = self.storage.presign_get(key, expires_in=URL_LIFETIME)
            urls.append(SignedUrl(request.media_id, variant, url, expires_at))
        return urls
