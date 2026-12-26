"""Gallery and memory detail (REQ-F-MEM-01/07)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from cherrylove.memories.application.queries.memories import GetMemory, ListMemories
from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId, MemoryMedia
from cherrylove.shared.application.pagination import PageRequest
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import DEFAULT_NOW, uuid7_at
from tests.fakes.memories import InMemoryMemoryReader, InMemoryMemoryRepository


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, STRANGER = _actor(1, 2), _actor(4, 5)
OLDER, NEWER, SAME_DAY, GONE = (MemoryId(uuid7_at(DEFAULT_NOW, tail)) for tail in (103, 100, 101, 102))


def _reader() -> InMemoryMemoryReader:
    memories = InMemoryMemoryRepository()
    for memory_id, day in ((OLDER, 1), (NEWER, 2), (SAME_DAY, 2), (GONE, 3)):
        memories.add(
            Memory.create(
                id=memory_id,
                couple_id=AUTHOR.couple_id,
                author_id=AUTHOR.user_id,
                memory_date=date(2026, 10, day),
                media=MemoryMedia(MediaKind.PHOTO, external_url="https://example.com/a.jpg"),
                description=None,
                song_id=None,
                place_id=None,
                now=DEFAULT_NOW,
            )
        )
    memories.rows[GONE] = replace(memories.rows[GONE], deleted_at=DEFAULT_NOW)
    return InMemoryMemoryReader(memories)


@pytest.mark.req("REQ-F-MEM-01")
def test_the_gallery_pages_by_date_then_id() -> None:
    use_case = ListMemories(_reader())
    page = use_case.execute(AUTHOR, PageRequest(None, 1))
    assert [memory.id for memory in page.results] == [SAME_DAY]
    assert page.next_position == {"memory_date": "2026-10-02", "id": str(SAME_DAY)}
    rest = use_case.execute(AUTHOR, PageRequest(page.next_position, 2))
    assert [memory.id for memory in rest.results] == [NEWER, OLDER]
    assert rest.next_position is None


@pytest.mark.req("REQ-F-MEM-07")
def test_a_view_is_audited_and_hidden_memories_are_unknown() -> None:
    reader, audit = _reader(), InMemoryAuditLog()
    use_case = GetMemory(reader, audit)
    assert use_case.execute(AUTHOR, NEWER.value).id == NEWER
    assert [event.action for event in audit.events] == ["memory.viewed"]
    for actor, memory_id in ((AUTHOR, GONE), (STRANGER, NEWER)):
        with pytest.raises(NotFound):
            use_case.execute(actor, memory_id.value)
    assert len(audit.events) == 1
