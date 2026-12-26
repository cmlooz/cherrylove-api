"""Linking memories from the song side (REQ-F-SONG-03/06/07; DEC-073, 082, 083, 084, 087)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest

from cherrylove.media.application.public import MediaRejected
from cherrylove.memories.application.commands.upsert_song import UpsertedSong, UpsertSong, UpsertSongCommand
from cherrylove.memories.domain.song import SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import FieldError
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import (
    InMemoryMediaFiles,
    InMemoryMemoryLinks,
    InMemorySongReader,
    InMemorySongRepository,
    LinkedMemory,
)
from tests.fakes.unit_of_work import InMemoryUnitOfWork

SONG, OTHER_SONG = uuid7_at(DEFAULT_NOW, 100), uuid7_at(DEFAULT_NOW, 101)
AUDIO = uuid7_at(DEFAULT_NOW, 201)
FIRST, SECOND, THIRD = (uuid7_at(DEFAULT_NOW, tail) for tail in (301, 302, 303))
UNKNOWN = uuid7_at(DEFAULT_NOW, 399)
VIDEO = SongSource.youtube("dQw4w9WgXcQ")


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        self.songs = InMemorySongRepository()
        self.memories = InMemoryMemoryLinks()
        self.media = InMemoryMediaFiles()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = UpsertSong(
            InMemoryUnitOfWork(),
            FixedClock(),
            self.songs,
            InMemorySongReader(self.songs, self.memories),
            self.memories,
            self.media,
            self.changes,
            self.audit,
        )

    def put(
        self, memory_ids: Sequence[uuid.UUID] = (), *, title: str = "our song", source: SongSource = VIDEO
    ) -> UpsertedSong:
        command = UpsertSongCommand(actor=AUTHOR, song_id=SONG, title=title, source=source, memory_ids=memory_ids)
        return self.use_case.execute(command)

    def memory(
        self, memory_id: uuid.UUID, actor: Actor = AUTHOR, *, song: uuid.UUID | None = None, deleted: bool = False
    ) -> LinkedMemory:
        return self.memories.add(
            LinkedMemory(
                memory_id,
                actor.couple_id,
                actor.user_id,
                None,
                deleted_at=DEFAULT_NOW if deleted else None,
                song_id=None if song is None else SongId(song),
            )
        )

    def forget(self) -> None:
        self.media.calls.clear()
        self.changes.changes.clear()
        self.audit.events.clear()


@pytest.mark.req("REQ-F-SONG-07", "DEC-083")
@pytest.mark.parametrize(
    ("actor", "song", "version"),
    [(AUTHOR, None, 2), (AUTHOR, OTHER_SONG, 2), (AUTHOR, SONG, 1), (PARTNER, SONG, 1)],
    ids=["own-free", "own-in-another-song", "own-already-here", "partner-already-here"],
)
def test_an_accepted_memory_ends_in_the_song(actor: Actor, song: uuid.UUID | None, version: int) -> None:
    world = World()
    world.put()
    world.memory(FIRST, actor, song=song)
    result = world.put([FIRST])
    assert result.detail.memory_ids == [FIRST]
    assert (world.memories.rows[FIRST].song_id, world.memories.rows[FIRST].version) == (SongId(SONG), version)


@pytest.mark.req("REQ-F-SONG-06", "DEC-084")
@pytest.mark.parametrize(
    ("actor", "song", "deleted", "sent"),
    [
        (PARTNER, None, False, FIRST),
        (PARTNER, OTHER_SONG, False, FIRST),
        (AUTHOR, None, False, UNKNOWN),
        (AUTHOR, SONG, True, FIRST),
        (STRANGER, None, False, FIRST),
    ],
    ids=["partner-free", "partner-in-another-song", "unknown", "deleted", "another-couple"],
)
def test_a_refused_memory_writes_nothing_and_is_audited(
    actor: Actor, song: uuid.UUID | None, deleted: bool, sent: uuid.UUID
) -> None:
    world = World()
    world.put()
    refused = world.memory(FIRST, actor, song=song, deleted=deleted)
    mine = world.memory(SECOND)
    world.forget()
    with pytest.raises(FieldError) as raised:
        world.put([sent, SECOND], title="renamed")
    assert (raised.value.pointer, raised.value.field_code) == ("/memory_ids/0", "invalid_reference")
    assert world.memories.rows == {FIRST: refused, SECOND: mine}
    assert world.songs.rows[SongId(SONG)].version == 1
    assert (world.changes.changes, world.audit.events) == ([], [])
    [event] = world.audit.rejected
    assert (event.entity_type, event.entity_id, event.action) == ("song", SONG, "song.updated")
    assert event.changes == {"reason": {"from": None, "to": "invalid_reference"}}


@pytest.mark.req("REQ-F-SONG-06")
def test_the_pointer_is_the_first_bad_index_as_sent() -> None:
    world = World()
    world.memory(FIRST)
    with pytest.raises(FieldError) as raised:
        world.put([FIRST, FIRST, UNKNOWN, THIRD])
    assert raised.value.pointer == "/memory_ids/2"


@pytest.mark.req("DEC-087")
@pytest.mark.parametrize("repeated", [False, True])
def test_a_hundred_different_ids_pass(repeated: bool) -> None:
    world = World()
    ids = [uuid7_at(DEFAULT_NOW, 1000 + n) for n in range(100)]
    for memory_id in ids:
        world.memory(memory_id)
    result = world.put([*ids, ids[0]] if repeated else ids)
    assert len(result.detail.memory_ids) == 100


@pytest.mark.req("DEC-087")
def test_a_hundred_and_one_are_refused_before_any_lock_and_not_audited() -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.put([uuid7_at(DEFAULT_NOW, 1000 + n) for n in range(101)])
    assert (raised.value.pointer, raised.value.field_code) == ("/memory_ids", "too_many_items")
    assert (world.memories.locked, world.songs.rows, world.audit.rejected) == ([], {}, [])


@pytest.mark.req("REQ-F-SONG-06")
@pytest.mark.parametrize("existing", [False, True], ids=["create", "edit"])
def test_a_refused_reference_wins_over_the_file(existing: bool) -> None:
    world = World()
    if existing:
        world.put()
    world.media.refusal = MediaRejected(rejection_code="undecodable")
    with pytest.raises(FieldError):
        world.put([UNKNOWN], source=SongSource.upload(AUDIO))
    assert world.media.calls == []


@pytest.mark.req("DEC-082")
def test_links_alone_leave_the_song_and_the_other_memories_untouched() -> None:
    world = World()
    world.put()
    song = world.songs.rows[SongId(SONG)]
    kept = world.memory(SECOND, song=SONG)
    world.memory(FIRST)
    world.forget()
    result = world.put([FIRST])
    assert (result.created, result.detail.song, world.songs.rows[SongId(SONG)]) == (False, song, song)
    assert result.detail.memory_ids == [SECOND, FIRST]
    assert world.memories.rows[SECOND] == kept
    assert [(event.action, event.entity_id) for event in world.audit.events] == [("memory.updated", FIRST)]
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("memory", FIRST, AUTHOR.user_id)
    ]


@pytest.mark.req("REQ-F-SONG-03", "REQ-F-SONG-07")
@pytest.mark.parametrize("existing", [False, True], ids=["create", "edit"])
def test_the_song_goes_before_its_memories_in_audit_and_changes(existing: bool) -> None:
    world = World()
    if existing:
        world.put()
        world.forget()
    world.memory(FIRST)
    world.memory(SECOND, song=OTHER_SONG)
    result = world.put([FIRST, SECOND], title="renamed")
    assert result.created is not existing
    action = "song.updated" if existing else "song.created"
    assert [(event.action, event.entity_id) for event in world.audit.events] == [
        (action, SONG),
        ("memory.updated", FIRST),
        ("memory.updated", SECOND),
    ]
    assert world.audit.events[2].changes == {
        "song_id": {"from": str(OTHER_SONG), "to": str(SONG)},
        "version": {"from": 1, "to": 2},
    }
    assert [(c.entity_type, c.entity_id) for c in world.changes.changes] == [
        ("song", SONG),
        ("memory", FIRST),
        ("memory", SECOND),
    ]


@pytest.mark.req("REQ-F-SYNC-05", "DEC-082")
def test_the_same_request_twice_writes_nothing_the_second_time() -> None:
    world = World()
    world.memory(FIRST)
    world.put([FIRST], source=SongSource.upload(AUDIO))
    memory, song = world.memories.rows[FIRST], world.songs.rows[SongId(SONG)]
    world.forget()
    result = world.put([FIRST], source=SongSource.upload(AUDIO))
    assert (result.created, result.detail.memory_ids) == (False, [FIRST])
    assert (world.memories.rows[FIRST], world.songs.rows[SongId(SONG)]) == (memory, song)
    assert (world.media.calls, world.changes.changes, world.audit.events) == ([], [], [])
