"""The song policies and what the audit log keeps of a song (REQ-F-SONG-05/08, REQ-F-LOG-02)."""

from __future__ import annotations

import dataclasses
from dataclasses import replace

import pytest

from cherrylove.memories.application.audit import SongSnapshot
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

AUTHOR, PARTNER = UserId(uuid7_at(DEFAULT_NOW, 2)), UserId(uuid7_at(DEFAULT_NOW, 3))
SOURCE = SongSource.youtube("dQw4w9WgXcQ")


def _song(note: str | None = "a note") -> Song:
    return Song.create(
        id=SongId(uuid7_at(DEFAULT_NOW, 100)),
        couple_id=CoupleId(uuid7_at(DEFAULT_NOW, 1)),
        author_id=AUTHOR,
        title="ours",
        source=SOURCE,
        note=note,
        now=DEFAULT_NOW,
    )


@pytest.mark.req("REQ-F-SONG-05")
def test_an_empty_note_is_none_and_an_equal_edit_is_the_same_song() -> None:
    song = _song("")
    assert (song.note, song.version) == (None, 1)
    assert song.edit(AUTHOR, title="ours", source=SOURCE, note="", now=DEFAULT_NOW) is song


@pytest.mark.req("REQ-F-SONG-08")
def test_only_the_author_writes_and_a_tombstone_stays() -> None:
    song = _song()
    with pytest.raises(NotAuthor):
        song.delete(PARTNER, now=DEFAULT_NOW)
    deleted = song.delete(AUTHOR, now=DEFAULT_NOW)
    assert deleted.delete(AUTHOR, now=DEFAULT_NOW) is deleted
    with pytest.raises(EntityDeleted):
        deleted.edit(AUTHOR, title="x", source=SOURCE, note=None, now=DEFAULT_NOW)
    with pytest.raises(NotFound):
        deleted.delete(PARTNER, now=DEFAULT_NOW)
    assert replace(song, deleted_at=None).is_visible_to(PARTNER)


@pytest.mark.req("REQ-F-LOG-02")
def test_the_audit_snapshot_has_every_field_of_the_song_and_its_source() -> None:
    def names(entity: type[Song | SongSource | SongSnapshot]) -> set[str]:
        return {field.name for field in dataclasses.fields(entity)}

    assert names(SongSnapshot) == (names(Song) - {"source"}) | {"source_type"} | (names(SongSource) - {"type"})
