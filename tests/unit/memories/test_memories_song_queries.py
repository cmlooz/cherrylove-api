"""Song list and detail (REQ-F-SONG-01/03)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from cherrylove.memories.application.queries.songs import GetSong, ListSongs
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.application.pagination import PageRequest
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import DEFAULT_NOW, uuid7_at
from tests.fakes.memories import InMemoryMemoryLinks, InMemorySongReader, InMemorySongRepository, LinkedMemory


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, STRANGER = _actor(1, 2), _actor(4, 5)
FIRST, SECOND, GONE = (SongId(uuid7_at(DEFAULT_NOW, tail)) for tail in (100, 101, 102))
MEMORY = uuid7_at(DEFAULT_NOW, 7)


def _reader() -> InMemorySongReader:
    songs = InMemorySongRepository()
    for song_id in (FIRST, SECOND, GONE):
        songs.add(
            Song.create(
                id=song_id,
                couple_id=AUTHOR.couple_id,
                author_id=AUTHOR.user_id,
                title="ours",
                source=SongSource.youtube("dQw4w9WgXcQ"),
                note=None,
                now=DEFAULT_NOW,
            )
        )
    songs.rows[GONE] = replace(songs.rows[GONE], deleted_at=DEFAULT_NOW)
    memories = InMemoryMemoryLinks()
    memories.add(LinkedMemory(MEMORY, AUTHOR.couple_id, AUTHOR.user_id, None, song_id=FIRST))
    return InMemorySongReader(songs, memories)


@pytest.mark.req("REQ-F-SONG-01")
def test_the_list_pages_live_songs_newest_first_with_their_memories() -> None:
    use_case = ListSongs(_reader())
    page = use_case.execute(AUTHOR, PageRequest(None, 1))
    assert [(item.song.id, item.memory_ids) for item in page.results] == [(SECOND, [])]
    assert page.next_position == {"id": str(SECOND)}
    rest = use_case.execute(AUTHOR, PageRequest(page.next_position, 1))
    assert [(item.song.id, item.memory_ids) for item in rest.results] == [(FIRST, [MEMORY])]
    assert rest.next_position is None


@pytest.mark.req("REQ-F-SONG-03")
def test_a_view_is_audited_and_hidden_songs_are_unknown() -> None:
    reader, audit = _reader(), InMemoryAuditLog()
    use_case = GetSong(reader, audit)
    assert use_case.execute(AUTHOR, FIRST.value).memory_ids == [MEMORY]
    assert [event.action for event in audit.events] == ["song.viewed"]
    for actor, song_id in ((AUTHOR, GONE), (STRANGER, FIRST)):
        with pytest.raises(NotFound):
            use_case.execute(actor, song_id.value)
    assert len(audit.events) == 1
