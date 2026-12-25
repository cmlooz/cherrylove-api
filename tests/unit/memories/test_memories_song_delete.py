"""Delete song use case (REQ-F-SONG-08, REQ-F-SYNC-05)."""

from __future__ import annotations

import pytest

from cherrylove.memories.application.commands.delete_song import DeleteSong
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import InMemoryMediaFiles, InMemoryMemoryLinks, InMemorySongRepository, LinkedMemory
from tests.fakes.unit_of_work import InMemoryUnitOfWork

SONG = SongId(uuid7_at(DEFAULT_NOW, 100))
MINE, THEIRS = uuid7_at(DEFAULT_NOW, 7), uuid7_at(DEFAULT_NOW, 8)
AUDIO = uuid7_at(DEFAULT_NOW, 201)


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        song = Song.create(
            id=SONG,
            couple_id=AUTHOR.couple_id,
            author_id=AUTHOR.user_id,
            title="our secret song",
            source=SongSource.upload(AUDIO),
            note=None,
            now=DEFAULT_NOW,
        )
        self.songs = InMemorySongRepository({song.id: song})
        self.memories = InMemoryMemoryLinks()
        self.memories.add(LinkedMemory(THEIRS, AUTHOR.couple_id, PARTNER.user_id, None, version=4, song_id=SONG))
        self.memories.add(LinkedMemory(MINE, AUTHOR.couple_id, AUTHOR.user_id, None, song_id=SONG))
        self.media = InMemoryMediaFiles()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = DeleteSong(
            InMemoryUnitOfWork(), FixedClock(), self.songs, self.memories, self.media, self.changes, self.audit
        )


@pytest.mark.req("REQ-F-SONG-08")
def test_delete_unlinks_the_memories_of_both_partners_and_drops_the_audio() -> None:
    world = World()
    world.use_case.execute(AUTHOR, SONG.value)
    song = world.songs.rows[SONG]
    assert (song.deleted_at, song.version, song.source.media_id) == (DEFAULT_NOW, 2, AUDIO)
    assert [(m.song_id, m.version) for m in (world.memories.rows[MINE], world.memories.rows[THEIRS])] == [
        (None, 2),
        (None, 5),
    ]
    assert world.media.calls == [("detach", AUDIO)]
    assert [(event.action, event.entity_id) for event in world.audit.events] == [
        ("memory.updated", MINE),
        ("memory.updated", THEIRS),
        ("song.deleted", SONG.value),
    ]
    assert world.audit.events[1].changes == {
        "song_id": {"from": str(SONG), "to": None},
        "version": {"from": 4, "to": 5},
    }
    assert world.audit.events[2].changes["version"] == {"from": 1, "to": 2}
    # The song goes last.
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("memory", MINE, AUTHOR.user_id),
        ("memory", THEIRS, PARTNER.user_id),
        ("song", SONG.value, AUTHOR.user_id),
    ]


@pytest.mark.req("REQ-F-SYNC-05")
def test_a_repeated_delete_has_no_effect() -> None:
    world = World()
    world.use_case.execute(AUTHOR, SONG.value)
    world.use_case.execute(AUTHOR, SONG.value)
    assert world.songs.rows[SONG].version == 2
    assert (len(world.changes.changes), len(world.audit.events), len(world.media.calls)) == (3, 3, 1)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(("actor", "error"), [(PARTNER, NotAuthor), (STRANGER, NotFound)])
def test_a_rejected_delete_is_audited(actor: Actor, error: type[Exception]) -> None:
    world = World()
    with pytest.raises(error):
        world.use_case.execute(actor, SONG.value)
    [event] = world.audit.rejected
    assert (event.action, event.outcome, event.entity_id) == ("song.deleted", "rejected", SONG.value)
    assert (world.audit.events, world.changes.changes, world.media.calls) == ([], [], [])
