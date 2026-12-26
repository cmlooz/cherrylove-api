"""Create upload use case (IMPL-API-001 F4.4; REQ-F-MEM-09/10, DEC-020, DEC-065)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import timedelta

import pytest

from cherrylove.backoffice.application.public import MediaLimits
from cherrylove.media.application.commands.create_upload import CreatedUpload, CreateUpload, CreateUploadCommand
from cherrylove.media.domain.asset import MediaKind
from cherrylove.media.domain.errors import FileTooLarge, MediaIdTaken, QuotaExceeded
from cherrylove.media.domain.keys import MediaId, quarantine_key
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import FieldError
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.media_repositories import InMemoryMediaAssetRepository, InMemoryMediaStorageRepository
from tests.fakes.object_storage import InMemoryObjectStorage
from tests.fakes.unit_of_work import InMemoryUnitOfWork

MEDIA = uuid7_at(DEFAULT_NOW, 100)
LIMITS = MediaLimits(couple_bytes=1000, photo_bytes=100, video_bytes=500, audio_bytes=200)
TTL = timedelta(minutes=15)


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


OWNER, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.assets = InMemoryMediaAssetRepository()
        self.quotas = InMemoryMediaStorageRepository(limit_bytes=LIMITS.couple_bytes)
        self.audit = InMemoryAuditLog()
        self.use_case = CreateUpload(
            InMemoryUnitOfWork(),
            self.clock,
            self.assets,
            self.quotas,
            InMemoryObjectStorage(),
            lambda: LIMITS,
            self.audit,
        )

    def create(
        self,
        actor: Actor = OWNER,
        *,
        media_id: uuid.UUID = MEDIA,
        kind: MediaKind = MediaKind.PHOTO,
        content_type: str = "image/jpeg",
        size_bytes: int = 80,
    ) -> CreatedUpload:
        command = CreateUploadCommand(
            actor=actor, media_id=media_id, kind=kind, content_type=content_type, size_bytes=size_bytes
        )
        return self.use_case.execute(command)

    def reserved(self) -> int:
        return self.quotas.rows[OWNER.couple_id].reserved_bytes


@pytest.mark.req("REQ-F-MEM-10")
def test_create_reserves_presigns_and_audits_once() -> None:
    world = World()
    upload = world.create()
    assert upload.expires_at == DEFAULT_NOW + TTL
    assert upload.post.fields["key"] == quarantine_key(OWNER.couple_id, MediaId(MEDIA))
    assert world.reserved() == 80
    assert [event.action for event in world.audit.events] == ["media.upload_started"]


@pytest.mark.req("REQ-F-MEM-10")
def test_a_repeat_reissues_without_reserving_or_auditing_again() -> None:
    world = World()
    world.create()
    world.clock.advance(timedelta(minutes=5))
    upload = world.create()
    assert upload.expires_at == world.clock.now() + TTL
    assert world.assets.rows[MediaId(MEDIA)].updated_at == world.clock.now()
    assert world.reserved() == 80
    assert len(world.audit.events) == 1


@pytest.mark.req("REQ-F-MEM-09")
@pytest.mark.parametrize(
    ("kind", "content_type", "limit"),
    [
        (MediaKind.PHOTO, "image/jpeg", 100),
        (MediaKind.AVATAR, "image/png", 100),
        (MediaKind.VIDEO, "video/mp4", 500),
        (MediaKind.AUDIO, "audio/mpeg", 200),
    ],
)
def test_the_limit_depends_on_the_kind(kind: MediaKind, content_type: str, limit: int) -> None:
    World().create(kind=kind, content_type=content_type, size_bytes=limit)
    world = World()
    with pytest.raises(FileTooLarge) as error:
        world.create(kind=kind, content_type=content_type, size_bytes=limit + 1)
    assert error.value.params == {"limit_bytes": limit}
    assert [event.changes["reason"] for event in world.audit.rejected] == [{"from": None, "to": "file_too_large"}]


@pytest.mark.req("REQ-F-MEM-10")
def test_over_the_couple_quota_is_refused_and_audited() -> None:
    world = World()
    for tail in (1, 2):
        media_id = uuid7_at(DEFAULT_NOW, tail)
        world.create(media_id=media_id, kind=MediaKind.VIDEO, content_type="video/mp4", size_bytes=500)
    with pytest.raises(QuotaExceeded) as error:
        world.create(size_bytes=1)
    assert error.value.params == {"limit_bytes": 1000}
    assert [event.outcome for event in world.audit.rejected] == ["rejected"]


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.parametrize(("actor", "size_bytes"), [(OWNER, 81), (OWNER, 101), (PARTNER, 80), (STRANGER, 80)])
def test_a_used_id_is_invalid_media(actor: Actor, size_bytes: int) -> None:
    world = World()
    world.create()
    with pytest.raises(MediaIdTaken) as error:
        world.create(actor, size_bytes=size_bytes)
    assert (error.value.pointer, error.value.field_code) == ("/media_id", "invalid_media")
    assert [event.changes["reason"] for event in world.audit.rejected] == [{"from": None, "to": "invalid_media"}]
    assert world.reserved() == 80


@pytest.mark.req("REQ-N-SEC-02")
def test_a_completed_upload_cannot_be_reissued() -> None:
    world = World()
    world.create()
    world.assets.save(replace(world.assets.rows[MediaId(MEDIA)], completed_at=DEFAULT_NOW))
    with pytest.raises(MediaIdTaken):
        world.create()


@pytest.mark.req("REQ-F-MEM-09")
def test_a_content_type_of_another_kind_is_invalid_choice() -> None:
    with pytest.raises(FieldError) as error:
        World().create(content_type="video/mp4")
    assert (error.value.pointer, error.value.field_code) == ("/content_type", "invalid_choice")


@pytest.mark.req("REQ-F-SYNC-03")
def test_the_media_id_must_be_a_uuid_v7() -> None:
    with pytest.raises(FieldError) as error:
        World().create(media_id=uuid.uuid4())
    assert (error.value.pointer, error.value.field_code) == ("/media_id", "invalid_uuid_version")
