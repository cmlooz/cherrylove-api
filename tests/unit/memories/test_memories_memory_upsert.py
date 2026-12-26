"""Upsert memory use case (REQ-F-MEM-07/08/10, REQ-F-SONG-07, REQ-F-SYNC-10)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from cherrylove.media.application.public import MediaRejected
from cherrylove.memories.application.commands.upsert_memory import UpsertMemory, UpsertMemoryCommand
from cherrylove.memories.domain.memory import MediaKind, MemoryId, MemoryMedia
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import DomainError, EntityDeleted, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import InMemoryMediaFiles, InMemoryMemoryLinks, InMemoryMemoryRepository
from tests.fakes.unit_of_work import InMemoryUnitOfWork

MEMORY = uuid7_at(DEFAULT_NOW, 100)
OLD, NEW = uuid7_at(DEFAULT_NOW, 201), uuid7_at(DEFAULT_NOW, 202)
SONG, PLACE = uuid7_at(DEFAULT_NOW, 301), uuid7_at(DEFAULT_NOW, 302)
UNKNOWN = uuid7_at(DEFAULT_NOW, 999)
WORDS = "private words"


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


def _photo(media_id: uuid.UUID = OLD, kind: MediaKind = MediaKind.PHOTO) -> MemoryMedia:
    return MemoryMedia(kind, media_id)


class World:
    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWork()
        self.memories = InMemoryMemoryRepository()
        self.links = InMemoryMemoryLinks()
        self.media = InMemoryMediaFiles()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = UpsertMemory(
            self.uow, FixedClock(), self.memories, self.links, self.media, self.changes, self.audit
        )
        # The partner's: a live link of either partner is accepted.
        self.links.songs.add(
            Song.create(
                id=SongId(SONG),
                couple_id=PARTNER.couple_id,
                author_id=PARTNER.user_id,
                title="ours",
                source=SongSource.youtube("dQw4w9WgXcQ"),
                note=None,
                now=DEFAULT_NOW,
            )
        )
        self.links.places.add(
            Place(
                id=PlaceId(PLACE),
                couple_id=PARTNER.couple_id,
                author_id=PARTNER.user_id,
                name="park",
                latitude=Decimal(0),
                longitude=Decimal(0),
                description=None,
                deleted_at=None,
                version=1,
                created_at=DEFAULT_NOW,
                updated_at=DEFAULT_NOW,
            )
        )

    def put(
        self,
        actor: Actor = AUTHOR,
        *,
        media: MemoryMedia | None = None,
        song_id: uuid.UUID | None = None,
        place_id: uuid.UUID | None = None,
        description: str | None = WORDS,
        memory_id: uuid.UUID = MEMORY,
    ) -> bool:
        command = UpsertMemoryCommand(
            actor=actor,
            memory_id=memory_id,
            memory_date=date(2026, 10, 31),
            media=media or _photo(),
            description=description,
            song_id=song_id,
            place_id=place_id,
        )
        return self.use_case.execute(command).created


@pytest.mark.req("REQ-F-MEM-08", "REQ-F-SONG-07")
def test_create_locks_the_links_attaches_the_file_and_records_without_content() -> None:
    world = World()
    assert world.put(song_id=SONG, place_id=PLACE)
    memory = world.memories.rows[MemoryId(MEMORY)]
    assert (memory.song_id, memory.place_id, memory.version) == (SongId(SONG), PlaceId(PLACE), 1)
    assert world.links.locked == [("song", SONG), ("place", PLACE)]
    assert world.media.calls == [("attach", OLD)]
    [change] = world.changes.changes
    assert (change.entity_type, change.entity_id, change.author_id) == ("memory", MEMORY, AUTHOR.user_id)
    [event] = world.audit.events
    assert event.action == "memory.created"
    assert event.changes["memory_date"] == {"from": None, "to": "2026-10-31"}
    assert WORDS not in repr(event)


@pytest.mark.req("REQ-F-SYNC-10")
def test_the_same_put_again_locks_but_changes_nothing() -> None:
    world = World()
    world.put(song_id=SONG)
    assert not world.put(song_id=SONG)
    assert world.memories.rows[MemoryId(MEMORY)].version == 1
    assert world.links.locked == [("song", SONG), ("song", SONG)]
    assert world.media.calls == [("attach", OLD)]
    assert (len(world.changes.changes), len(world.audit.events)) == (1, 1)


@pytest.mark.req("REQ-F-SONG-07")
@pytest.mark.parametrize(
    ("song_id", "place_id", "pointer"),
    [(UNKNOWN, None, "/song_id"), (None, UNKNOWN, "/place_id"), (UNKNOWN, UNKNOWN, "/song_id")],
    ids=["song", "place", "song-first"],
)
def test_a_refused_link_rolls_back_the_new_row_before_any_file(
    song_id: uuid.UUID | None, place_id: uuid.UUID | None, pointer: str
) -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.put(song_id=song_id, place_id=place_id)
    assert (raised.value.pointer, raised.value.field_code) == (pointer, "invalid_reference")
    assert (world.uow.rollbacks, world.media.calls, world.changes.changes, world.audit.events) == (1, [], [], [])
    [event] = world.audit.rejected
    assert (event.action, event.entity_type) == ("memory.created", "memory")


@pytest.mark.req("REQ-F-SYNC-10")
def test_a_refused_link_is_not_taken_for_no_change() -> None:
    world = World()
    world.put()
    with pytest.raises(FieldError) as raised:
        world.put(place_id=UNKNOWN)
    assert raised.value.pointer == "/place_id"
    assert [event.action for event in world.audit.rejected] == ["memory.updated"]


@pytest.mark.req("REQ-N-SEC-01", "REQ-F-MEM-07")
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
def test_the_entity_judges_before_the_links(deleted: bool, actor: Actor, error: type[Exception]) -> None:
    world = World()
    world.put()
    if deleted:
        memory_id = MemoryId(MEMORY)
        world.memories.rows[memory_id] = replace(world.memories.rows[memory_id], deleted_at=DEFAULT_NOW)
    with pytest.raises(error):
        world.put(actor, media=_photo(NEW), song_id=UNKNOWN)
    assert world.media.calls == [("attach", OLD)]
    assert (len(world.changes.changes), len(world.audit.events), len(world.audit.rejected)) == (1, 1, 1)


@pytest.mark.req("REQ-F-SYNC-10")
def test_a_taken_id_is_unknown_and_never_attaches() -> None:
    world = World()
    world.put()
    world.media.calls.clear()
    with pytest.raises(NotFound):
        world.put(STRANGER, media=_photo(NEW))
    assert (world.media.calls, len(world.changes.changes)) == ([], 1)


@pytest.mark.req("REQ-F-MEM-08")
def test_the_same_file_cannot_change_kind() -> None:
    world = World()
    world.put()
    with pytest.raises(FieldError) as raised:
        world.put(media=_photo(OLD, MediaKind.VIDEO))
    assert (raised.value.pointer, raised.value.field_code) == ("/media_id", "invalid_media")
    assert world.media.calls == [("attach", OLD)]


@pytest.mark.req("REQ-F-MEM-10")
@pytest.mark.parametrize(
    ("media", "calls"),
    [
        (_photo(NEW), [("attach", NEW), ("detach", OLD)]),
        (MemoryMedia(MediaKind.PHOTO, external_url="https://example.com/a.jpg"), [("detach", OLD)]),
    ],
    ids=["another-file", "a-link"],
)
def test_an_edit_attaches_the_new_file_before_it_detaches_the_old(
    media: MemoryMedia, calls: list[tuple[str, uuid.UUID]]
) -> None:
    world = World()
    world.put()
    world.media.calls.clear()
    world.put(media=media)
    assert world.media.calls == calls
    assert world.memories.rows[MemoryId(MEMORY)].version == 2
    assert [event.action for event in world.audit.events] == ["memory.created", "memory.updated"]
    assert world.audit.events[1].changes["version"] == {"from": 1, "to": 2}


@pytest.mark.req("DEC-080")
@pytest.mark.parametrize(
    "refusal", [FieldError("/media_id", "invalid_media"), MediaRejected(rejection_code="undecodable")]
)
def test_a_refused_new_file_leaves_the_row(refusal: DomainError) -> None:
    world = World()
    world.put()
    before = world.memories.rows[MemoryId(MEMORY)]
    world.media.refusal = refusal
    with pytest.raises(type(refusal)):
        world.put(media=_photo(NEW))
    assert world.memories.rows[MemoryId(MEMORY)] == before
    assert (len(world.changes.changes), len(world.audit.rejected)) == (1, 1)


@pytest.mark.req("REQ-F-SYNC-10")
def test_an_id_that_is_not_a_uuid7_is_not_audited() -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.put(memory_id=uuid.uuid4())
    assert (raised.value.pointer, raised.value.field_code) == ("/memory_id", "invalid_uuid_version")
    assert (world.audit.rejected, world.memories.rows, world.links.locked) == ([], {}, [])
