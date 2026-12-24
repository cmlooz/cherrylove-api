"""Signed URL batch use case (IMPL-API-001 F4.7; ADR-007 §5, DEC-067, REQ-N-SEC-06)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from cherrylove.media.application.queries.signed_urls import CreateSignedUrls, SignedUrl, UrlRequest
from cherrylove.media.domain.asset import MediaAsset, MediaKind, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.media_repositories import InMemoryMediaAssetRepository
from tests.fakes.object_storage import InMemoryObjectStorage


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


OWNER, STRANGER = _actor(1, 2), _actor(4, 5)


def _pending(tail: int, actor: Actor = OWNER) -> MediaAsset:
    return MediaAsset.start(
        id=MediaId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=actor.couple_id,
        owner_id=actor.user_id,
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=80,
        now=DEFAULT_NOW,
    )


def _ready(tail: int, actor: Actor = OWNER) -> MediaAsset:
    return _pending(tail, actor).mark_ready(stored_bytes=90, variants=(Variant.THUMB_400,), now=DEFAULT_NOW)


@dataclass
class SlowSigningStorage(InMemoryObjectStorage):
    """Each signature takes a second, so a clock read after signing would show."""

    clock: FixedClock = field(default_factory=FixedClock)

    def presign_get(self, key: str, *, expires_in: timedelta) -> str:
        self.clock.advance(timedelta(seconds=1))
        return super().presign_get(key, expires_in=expires_in)


def _execute(assets: list[MediaAsset], *requests: tuple[MediaAsset, str]) -> list[SignedUrl]:
    clock = FixedClock()
    repository = InMemoryMediaAssetRepository({asset.id: asset for asset in assets})
    use_case = CreateSignedUrls(clock, repository, SlowSigningStorage(clock=clock))
    return use_case.execute(OWNER, [UrlRequest(asset.id.value, variant) for asset, variant in requests])


@pytest.mark.req("REQ-N-SEC-06")
def test_repeats_give_one_url_in_first_request_order_expiring_in_ten_minutes() -> None:
    first, second = _ready(100), _ready(101)

    urls = _execute(
        [first, second],
        (second, "thumb_400"),
        (first, "original"),
        (second, "thumb_400"),
        (second, "original"),
    )

    assert [(url.media_id, url.variant) for url in urls] == [
        (second.id.value, Variant.THUMB_400),
        (first.id.value, Variant.ORIGINAL),
        (second.id.value, Variant.ORIGINAL),
    ]
    assert {url.expires_at for url in urls} == {DEFAULT_NOW + timedelta(minutes=10)}
    key = f"media/{OWNER.couple_id}/{second.id}/thumb_400"
    assert urls[0].url == f"https://storage.invalid/bucket/{key}?expires=600"


@pytest.mark.req("REQ-N-SEC-06")
def test_what_is_not_ready_or_not_there_is_left_out() -> None:
    ready = _ready(100)
    pending = _pending(101)
    rejected = _pending(102).reject(RejectionCode.UNDECODABLE, now=DEFAULT_NOW)
    deleted = _ready(103).delete(now=DEFAULT_NOW)
    theirs = _ready(104, STRANGER)
    unknown = _ready(105)

    urls = _execute(
        [ready, pending, rejected, deleted, theirs],
        (pending, "original"),
        (rejected, "original"),
        (deleted, "original"),
        (theirs, "original"),
        (unknown, "original"),
        (ready, "poster_800"),
        (ready, "nonsense"),
        (ready, ""),
        (ready, "original"),
    )

    assert [(url.media_id, url.variant) for url in urls] == [(ready.id.value, Variant.ORIGINAL)]
