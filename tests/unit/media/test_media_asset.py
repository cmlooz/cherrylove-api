"""Media asset transitions (IMPL-API-001 F4.3; REQ-F-MEM-09, DEC-065, DEC-068, ADR-007 §3)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cherrylove.media.domain.asset import CONTENT_TYPES, MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.errors import InvalidAssetTransition, MediaRejected
from cherrylove.media.domain.keys import MediaId, Variant
from cherrylove.shared.domain.errors import FieldError, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

NOW = DEFAULT_NOW
LATER = NOW + timedelta(minutes=10)
COUPLE = CoupleId(uuid7_at(NOW, 1))
OWNER = UserId(uuid7_at(NOW, 2))
MEDIA = MediaId(uuid7_at(NOW, 3))


def start(kind: MediaKind = MediaKind.PHOTO, content_type: str = "image/jpeg") -> MediaAsset:
    return MediaAsset.start(
        id=MEDIA, couple_id=COUPLE, owner_id=OWNER, kind=kind, content_type=content_type, size_bytes=100, now=NOW
    )


def completed() -> MediaAsset:
    return start().complete(now=NOW)


def ready() -> MediaAsset:
    return completed().mark_ready(stored_bytes=150, variants=(Variant.THUMB_400,), now=NOW)


def rejected() -> MediaAsset:
    return completed().reject(RejectionCode.UNDECODABLE, now=NOW)


def deleted() -> MediaAsset:
    return start().delete(now=NOW)


@pytest.mark.req("REQ-F-MEM-09")
def test_a_new_asset_is_pending_and_nothing_has_happened_to_it() -> None:
    asset = start()
    assert asset.status is MediaStatus.PENDING
    assert (asset.stored_bytes, asset.variants, asset.rejection_code) == (None, (), None)
    assert (asset.completed_at, asset.ready_at, asset.attached_at) == (None, None, None)
    assert asset.created_at == asset.updated_at == NOW


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("kind", "content_type"), [(kind, content_type) for kind in MediaKind for content_type in CONTENT_TYPES[kind]]
)
def test_each_kind_accepts_its_content_types(kind: MediaKind, content_type: str) -> None:
    assert start(kind, content_type).declared_content_type == content_type


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("kind", "content_type"),
    [
        (MediaKind.PHOTO, "video/mp4"),
        (MediaKind.VIDEO, "audio/mp4"),
        (MediaKind.AUDIO, "video/mp4"),
        (MediaKind.AVATAR, "image/heic"),
    ],
)
def test_a_content_type_that_does_not_fit_the_kind_is_refused(kind: MediaKind, content_type: str) -> None:
    with pytest.raises(FieldError) as error:
        start(kind, content_type)
    assert (error.value.pointer, error.value.field_code) == ("/content_type", "invalid_choice")


@pytest.mark.req("REQ-F-MEM-09")
def test_reissue_renews_updated_at_before_complete() -> None:
    asset = start().reissue(now=LATER)
    assert (asset.created_at, asset.updated_at, asset.status) == (NOW, LATER, MediaStatus.PENDING)


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize("asset", [completed(), ready(), rejected(), deleted()])
def test_reissue_is_refused_after_complete(asset: MediaAsset) -> None:
    with pytest.raises(InvalidAssetTransition):
        asset.reissue(now=LATER)


@pytest.mark.req("REQ-F-MEM-09")
def test_complete_sets_completed_at_once() -> None:
    asset = start().complete(now=LATER)
    assert (asset.completed_at, asset.status) == (LATER, MediaStatus.PENDING)
    assert asset.complete(now=LATER + timedelta(minutes=1)) is asset


@pytest.mark.req("REQ-F-MEM-09")
def test_complete_on_a_ready_file_changes_nothing() -> None:
    asset = ready()
    assert asset.complete(now=LATER) is asset


@pytest.mark.req("REQ-F-MEM-09")
def test_complete_on_a_rejected_file_is_media_rejected() -> None:
    with pytest.raises(MediaRejected) as error:
        rejected().complete(now=LATER)
    assert error.value.params == {"rejection_code": "undecodable"}


@pytest.mark.req("REQ-F-MEM-09")
def test_complete_on_a_deleted_file_is_not_found() -> None:
    with pytest.raises(NotFound):
        deleted().complete(now=LATER)


@pytest.mark.req("REQ-F-MEM-09")
def test_a_pending_file_becomes_ready() -> None:
    asset = completed().mark_ready(stored_bytes=150, variants=(Variant.THUMB_400,), now=LATER)
    assert (asset.status, asset.stored_bytes, asset.variants) == (MediaStatus.READY, 150, (Variant.THUMB_400,))
    assert asset.ready_at == asset.updated_at == LATER


@pytest.mark.req("REQ-F-MEM-09")
def test_a_pending_file_is_rejected_with_its_code() -> None:
    asset = completed().reject(RejectionCode.TYPE_MISMATCH, now=LATER)
    assert (asset.status, asset.rejection_code, asset.updated_at) == (
        MediaStatus.REJECTED,
        RejectionCode.TYPE_MISMATCH,
        LATER,
    )


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize("asset", [ready(), rejected(), deleted()])
def test_only_a_pending_file_is_marked_ready_or_rejected(asset: MediaAsset) -> None:
    with pytest.raises(InvalidAssetTransition):
        asset.mark_ready(stored_bytes=1, variants=(), now=LATER)
    with pytest.raises(InvalidAssetTransition):
        asset.reject(RejectionCode.UNDECODABLE, now=LATER)


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize("asset", [start(), completed(), ready(), rejected()])
def test_delete_from_any_live_status(asset: MediaAsset) -> None:
    gone = asset.delete(now=LATER)
    assert (gone.status, gone.updated_at) == (MediaStatus.DELETED, LATER)


@pytest.mark.req("REQ-F-MEM-09")
def test_a_deleted_file_is_not_deleted_again() -> None:
    with pytest.raises(InvalidAssetTransition):
        deleted().delete(now=LATER)
