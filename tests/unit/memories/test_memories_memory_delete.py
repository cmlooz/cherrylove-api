"""Delete memory use case (REQ-F-MEM-07, REQ-F-SYNC-10)."""

from __future__ import annotations

from datetime import date

import pytest

from cherrylove.memories.application.commands.delete_memory import DeleteMemory
from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId, MemoryMedia
from cherrylove.memories.domain.song import SongId
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import InMemoryMediaFiles, InMemoryMemoryRepository
from tests.fakes.unit_of_work import InMemoryUnitOfWork

MEMORY = MemoryId(uuid7_at(DEFAULT_NOW, 100))
FILE = uuid7_at(DEFAULT_NOW, 201)


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        self.memories = InMemoryMemoryRepository()
        self.media = InMemoryMediaFiles()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = DeleteMemory(
            InMemoryUnitOfWork(), FixedClock(), self.memories, self.media, self.changes, self.audit
        )
        self.memories.add(
            Memory.create(
                id=MEMORY,
                couple_id=AUTHOR.couple_id,
                author_id=AUTHOR.user_id,
                memory_date=date(2026, 10, 31),
                media=MemoryMedia(MediaKind.VIDEO, FILE),
                description="private words",
                song_id=SongId(uuid7_at(DEFAULT_NOW, 301)),
                place_id=None,
                now=DEFAULT_NOW,
            )
        )


@pytest.mark.req("REQ-F-MEM-07", "REQ-F-SYNC-10")
def test_delete_keeps_the_columns_drops_the_file_and_is_idempotent() -> None:
    world = World()
    before = world.memories.rows[MEMORY]
    world.use_case.execute(AUTHOR, MEMORY.value)
    world.use_case.execute(AUTHOR, MEMORY.value)
    after = world.memories.rows[MEMORY]
    assert (after.version, after.song_id, after.media) == (2, before.song_id, before.media)
    assert after.deleted_at is not None
    assert world.media.calls == [("detach", FILE)]
    assert [event.action for event in world.audit.events] == ["memory.deleted"]
    assert world.audit.events[0].changes["version"] == {"from": 1, "to": 2}
    assert "private words" not in repr(world.audit.events)
    [change] = world.changes.changes
    assert (change.entity_type, change.entity_id) == ("memory", MEMORY.value)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(("actor", "error"), [(PARTNER, NotAuthor), (STRANGER, NotFound)])
def test_a_refused_delete_is_audited(actor: Actor, error: type[Exception]) -> None:
    world = World()
    with pytest.raises(error):
        world.use_case.execute(actor, MEMORY.value)
    [event] = world.audit.rejected
    assert (event.action, event.entity_type) == ("memory.deleted", "memory")
    assert (world.media.calls, world.changes.changes) == ([], [])
