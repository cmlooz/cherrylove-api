"""Builders for media table tests."""

from __future__ import annotations

import uuid

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaAsset, MediaKind
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user


def member() -> tuple[Couple, User]:
    """A couple with one member; the email is unique because transaction tests leave their rows behind."""
    user = make_user(f"m.{uuid.uuid4().hex}@example.com")
    return make_couple(user), user


def new_asset(couple: Couple, owner: User, *, size_bytes: int = 100, media_id: MediaId | None = None) -> MediaAsset:
    return MediaAsset.start(
        id=media_id or MediaId(uuid.uuid7()),
        couple_id=CoupleId(couple.id),
        owner_id=UserId(owner.id),
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=size_bytes,
        now=CREATED_AT,
    )
