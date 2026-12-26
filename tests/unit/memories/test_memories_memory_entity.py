"""The memory entity and its media (REQ-F-MEM-01/07/08/10)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date

import pytest

from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId, MemoryMedia
from cherrylove.shared.domain.errors import EntityDeleted, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

AUTHOR, PARTNER = UserId(uuid7_at(DEFAULT_NOW, 2)), UserId(uuid7_at(DEFAULT_NOW, 3))
LINK = MemoryMedia(MediaKind.PHOTO, external_url="https://example.com/a.jpg")


def _memory(description: str | None = "ours") -> Memory:
    return Memory.create(
        id=MemoryId(uuid7_at(DEFAULT_NOW, 100)),
        couple_id=CoupleId(uuid7_at(DEFAULT_NOW, 1)),
        author_id=AUTHOR,
        memory_date=date(2026, 10, 31),
        media=LINK,
        description=description,
        song_id=None,
        place_id=None,
        now=DEFAULT_NOW,
    )


def _edit(memory: Memory, user_id: UserId, *, description: str | None) -> Memory:
    return memory.edit(
        user_id,
        memory_date=memory.memory_date,
        media=memory.media,
        description=description,
        song_id=None,
        place_id=None,
        now=DEFAULT_NOW,
    )


@pytest.mark.req("REQ-F-MEM-08")
@pytest.mark.parametrize(
    ("media_id", "url", "pointer", "code"),
    [
        (None, None, "", "exactly_one_required"),
        (uuid.uuid7(), "https://example.com/a.jpg", "", "exactly_one_required"),
        (None, "http://example.com/a.jpg", "/external_url", "not_https"),
    ],
    ids=["neither", "both", "not-https"],
)
def test_the_media_is_exactly_one_https_source(
    media_id: uuid.UUID | None, url: str | None, pointer: str, code: str
) -> None:
    with pytest.raises(FieldError) as raised:
        MemoryMedia(MediaKind.PHOTO, media_id, url)
    assert (raised.value.pointer, raised.value.field_code) == (pointer, code)


@pytest.mark.req("REQ-F-MEM-07")
def test_an_empty_description_is_none_and_an_equal_edit_is_the_same_memory() -> None:
    memory = _memory("")
    assert memory.description is None
    assert _edit(memory, AUTHOR, description="") is memory
    assert _edit(memory, AUTHOR, description="new").description == "new"


@pytest.mark.req("REQ-F-MEM-07", "REQ-F-SYNC-10")
def test_only_the_author_writes_and_a_tombstone_is_final() -> None:
    memory = _memory()
    with pytest.raises(NotAuthor):
        _edit(memory, PARTNER, description="x")
    with pytest.raises(NotAuthor):
        memory.delete(PARTNER, now=DEFAULT_NOW)
    deleted = memory.delete(AUTHOR, now=DEFAULT_NOW)
    assert deleted.delete(AUTHOR, now=DEFAULT_NOW) is deleted
    with pytest.raises(EntityDeleted):
        _edit(deleted, AUTHOR, description="x")
    with pytest.raises(NotFound):
        _edit(replace(deleted), PARTNER, description="x")
