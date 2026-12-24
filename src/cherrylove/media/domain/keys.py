"""Object storage layout (ADR-007 §7). Keys are built only from typed IDs and a closed set of variants."""

from __future__ import annotations

from enum import StrEnum

from cherrylove.shared.domain.ids import CoupleId, Uuid7


class MediaId(Uuid7):
    __slots__ = ()


class Variant(StrEnum):
    ORIGINAL = "original"
    THUMB_400 = "thumb_400"
    DISPLAY_1600 = "display_1600"
    POSTER_800 = "poster_800"
    AVATAR_256 = "avatar_256"


def quarantine_key(couple_id: CoupleId, media_id: MediaId) -> str:
    return f"quarantine/{couple_id}/{media_id}"


def asset_prefix(couple_id: CoupleId, media_id: MediaId) -> str:
    """Every stored object of one asset; the trailing slash keeps the match to that asset."""
    return f"media/{couple_id}/{media_id}/"


def variant_key(couple_id: CoupleId, media_id: MediaId, variant: Variant) -> str:
    return f"{asset_prefix(couple_id, media_id)}{variant}"


def require_asset_prefix(prefix: str) -> None:
    """Guard of prefix deletion: anything shallower than one asset would delete a couple or the bucket."""
    segments = prefix.removesuffix("/").split("/")
    if len(segments) < 3 or not all(segments):
        raise ValueError("The prefix must identify one asset: at least three non-empty segments.")
