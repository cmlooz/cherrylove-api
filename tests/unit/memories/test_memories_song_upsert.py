"""Upsert song use case (REQ-F-SONG-05/06/08, REQ-F-SYNC-03/05)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from cherrylove.media.application.public import MediaRejected
from cherrylove.memories.application.commands.upsert_song import UpsertSong, UpsertSongCommand
from cherrylove.memories.domain.song import SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import DomainError, EntityDeleted, FieldError, NotAuthor, NotFound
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

SONG = uuid7_at(DEFAULT_NOW, 100)
OLD, NEW = uuid7_at(DEFAULT_NOW, 201), uuid7_at(DEFAULT_NOW, 202)
TITLE = "our secret song"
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


def _command(actor: Actor = AUTHOR, *, source: SongSource = VIDEO, song_id: uuid.UUID = SONG) -> UpsertSongCommand:
    return UpsertSongCommand(actor=actor, song_id=song_id, title=TITLE, source=source, note="private words")


@pytest.mark.req("REQ-F-SONG-05")
def test_create_attaches_the_audio_and_records_without_content() -> None:
    world = World()
    result = world.use_case.execute(_command(source=SongSource.upload(OLD)))
    assert (result.created, result.detail.memory_ids, result.detail.song.version) == (True, [], 1)
    assert world.media.calls == [("attach", OLD)]
    [change] = world.changes.changes
    assert (change.entity_type, change.entity_id, change.author_id) == ("song", SONG, AUTHOR.user_id)
    [event] = world.audit.events
    assert event.action == "song.created"
    assert TITLE not in repr(event)
    assert "private words" not in repr(event)


@pytest.mark.req("REQ-F-SYNC-05")
def test_a_repeated_write_has_no_effect() -> None:
    world = World()
    world.use_case.execute(_command(source=SongSource.upload(OLD)))
    result = world.use_case.execute(_command(source=SongSource.upload(OLD)))
    assert (result.created, result.detail.song.version) == (False, 1)
    assert world.media.calls == [("attach", OLD)]
    assert (len(world.changes.changes), len(world.audit.events)) == (1, 1)


@pytest.mark.req("REQ-F-SONG-08")
@pytest.mark.parametrize(
    ("source", "calls"),
    [(SongSource.upload(NEW), [("attach", NEW), ("detach", OLD)]), (VIDEO, [("detach", OLD)])],
    ids=["another-file", "no-file"],
)
def test_an_edit_attaches_the_new_file_before_it_detaches_the_old(
    source: SongSource, calls: list[tuple[str, uuid.UUID]]
) -> None:
    world = World()
    world.use_case.execute(_command(source=SongSource.upload(OLD)))
    memory = world.memories.add(
        LinkedMemory(uuid7_at(DEFAULT_NOW, 7), PARTNER.couple_id, PARTNER.user_id, None, song_id=SongId(SONG))
    )
    world.media.calls.clear()
    result = world.use_case.execute(_command(source=source))
    assert (result.created, result.detail.song.version, result.detail.memory_ids) == (False, 2, [memory.id])
    assert world.media.calls == calls
    assert [event.action for event in world.audit.events] == ["song.created", "song.updated"]
    assert world.audit.events[1].changes["version"] == {"from": 1, "to": 2}


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(
    ("deleted", "actor", "error"),
    [
        (False, PARTNER, NotAuthor),
        (False, STRANGER, NotFound),
        (True, AUTHOR, EntityDeleted),
        (True, PARTNER, NotFound),
    ],
    ids=["partner", "another-couple", "own-tombstone", "partner-tombstone"],
)
def test_a_rejected_write_is_audited_and_touches_no_file(deleted: bool, actor: Actor, error: type[Exception]) -> None:
    world = World()
    world.use_case.execute(_command())
    if deleted:
        song_id = SongId(SONG)
        world.songs.rows[song_id] = replace(world.songs.rows[song_id], deleted_at=DEFAULT_NOW)
    with pytest.raises(error):
        world.use_case.execute(_command(actor, source=SongSource.upload(NEW)))
    [event] = world.audit.rejected
    assert (event.entity_type, event.outcome, event.entity_id) == ("song", "rejected", SONG)
    assert (world.media.calls, len(world.changes.changes), len(world.audit.events)) == ([], 1, 1)


@pytest.mark.req("DEC-080", "REQ-F-SONG-06")
@pytest.mark.parametrize(
    ("refusal", "reason"),
    [
        (FieldError("/source/media_id", "invalid_media"), "invalid_media"),
        (MediaRejected(rejection_code="undecodable"), "media_rejected"),
    ],
)
def test_a_refused_file_is_audited(refusal: DomainError, reason: str) -> None:
    world = World()
    world.media.refusal = refusal
    with pytest.raises(type(refusal)):
        world.use_case.execute(_command(source=SongSource.upload(NEW)))
    [event] = world.audit.rejected
    assert (event.action, event.changes) == ("song.created", {"reason": {"from": None, "to": reason}})
    assert (world.audit.events, world.changes.changes) == ([], [])


@pytest.mark.req("REQ-F-SYNC-03")
def test_an_id_that_is_not_a_uuid7_is_not_audited() -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.use_case.execute(_command(song_id=uuid.uuid4()))
    assert (raised.value.pointer, raised.value.field_code) == ("/song_id", "invalid_uuid_version")
    assert (world.audit.rejected, world.songs.rows) == ([], {})
