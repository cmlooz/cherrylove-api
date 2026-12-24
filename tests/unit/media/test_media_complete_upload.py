"""Complete upload use case (IMPL-API-001 F4.4; REQ-F-MEM-09, ADR-007 §3, DEC-065)."""

from __future__ import annotations

import pytest

from cherrylove.media.application.commands.complete_upload import CompleteUpload
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.errors import MediaRejected
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.job_queue import InMemoryJobQueue
from tests.fakes.media_repositories import InMemoryMediaAssetRepository
from tests.fakes.unit_of_work import InMemoryUnitOfWork

MEDIA = MediaId(uuid7_at(DEFAULT_NOW, 100))


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


OWNER, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)

PENDING = MediaAsset.start(
    id=MEDIA,
    couple_id=OWNER.couple_id,
    owner_id=OWNER.user_id,
    kind=MediaKind.PHOTO,
    content_type="image/jpeg",
    size_bytes=80,
    now=DEFAULT_NOW,
)


class World:
    def __init__(self, asset: MediaAsset = PENDING) -> None:
        self.assets = InMemoryMediaAssetRepository({asset.id: asset})
        self.jobs = InMemoryJobQueue()
        self.audit = InMemoryAuditLog()
        self.use_case = CompleteUpload(InMemoryUnitOfWork(), FixedClock(), self.assets, self.jobs, self.audit)


@pytest.mark.req("REQ-F-MEM-09")
def test_complete_enqueues_the_validation_once() -> None:
    world = World()
    for _ in range(2):
        assert world.use_case.execute(OWNER, MEDIA.value).completed_at == DEFAULT_NOW
    [job] = world.jobs.jobs
    assert (job.job, job.queue, job.idempotency_key) == ("media.validate_asset", "media", f"media.validate:{MEDIA}")
    assert job.payload == {"couple_id": str(OWNER.couple_id), "media_id": str(MEDIA)}


@pytest.mark.req("REQ-F-MEM-09")
def test_a_ready_asset_is_left_as_it_is() -> None:
    ready = PENDING.mark_ready(stored_bytes=90, variants=(), now=DEFAULT_NOW)
    world = World(ready)
    assert world.use_case.execute(OWNER, MEDIA.value) == ready
    assert world.jobs.jobs == []


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.parametrize(
    ("actor", "asset"),
    [(PARTNER, PENDING), (STRANGER, PENDING), (OWNER, PENDING.delete(now=DEFAULT_NOW))],
)
def test_what_the_actor_cannot_see_is_not_found(actor: Actor, asset: MediaAsset) -> None:
    world = World(asset)
    with pytest.raises(NotFound):
        world.use_case.execute(actor, MEDIA.value)
    assert world.jobs.jobs == []
    assert [event.changes["reason"] for event in world.audit.rejected] == [{"from": None, "to": "not_found"}]


@pytest.mark.req("REQ-F-MEM-09")
def test_a_rejected_asset_answers_media_rejected() -> None:
    world = World(PENDING.reject(RejectionCode.SIZE_MISMATCH, now=DEFAULT_NOW))
    with pytest.raises(MediaRejected) as error:
        world.use_case.execute(OWNER, MEDIA.value)
    assert error.value.params == {"rejection_code": "size_mismatch"}
    assert world.assets.rows[MEDIA].status is MediaStatus.REJECTED
    assert [event.outcome for event in world.audit.rejected] == ["rejected"]
