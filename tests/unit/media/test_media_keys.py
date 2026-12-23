"""Object storage layout (ADR-007 §7)."""

from __future__ import annotations

import pytest

from cherrylove.media.domain.keys import (
    MediaId,
    Variant,
    asset_prefix,
    quarantine_key,
    require_asset_prefix,
    variant_key,
)
from cherrylove.shared.domain.ids import CoupleId
from tests.fakes.clock import FixedClock, SequentialIdGenerator

IDS = SequentialIdGenerator(FixedClock())
COUPLE = CoupleId(IDS.new())
MEDIA = MediaId(IDS.new())


@pytest.mark.req("REQ-N-SEC-06")
def test_keys_follow_the_layout() -> None:
    assert quarantine_key(COUPLE, MEDIA) == f"quarantine/{COUPLE}/{MEDIA}"
    assert asset_prefix(COUPLE, MEDIA) == f"media/{COUPLE}/{MEDIA}/"
    assert variant_key(COUPLE, MEDIA, Variant.ORIGINAL) == f"media/{COUPLE}/{MEDIA}/original"
    assert variant_key(COUPLE, MEDIA, Variant.THUMB_400) == f"media/{COUPLE}/{MEDIA}/thumb_400"


@pytest.mark.req("REQ-N-SEC-06")
def test_a_prefix_of_one_asset_is_accepted() -> None:
    require_asset_prefix(asset_prefix(COUPLE, MEDIA))
    require_asset_prefix(quarantine_key(COUPLE, MEDIA))


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.parametrize("prefix", ["", "/", "media/", "media/couple", "media/couple/", "media//asset/", "//a/b"])
def test_an_empty_or_shallow_prefix_is_refused(prefix: str) -> None:
    with pytest.raises(ValueError, match="one asset"):
        require_asset_prefix(prefix)
