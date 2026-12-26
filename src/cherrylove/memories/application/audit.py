"""Memories audit events (ADR-008 §2-3): names, titles, coordinates, texts and links are content, so only the
fact that they changed is kept.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date, datetime

from cherrylove.media.application.public import MediaRejected
from cherrylove.memories.application.ports import LockedMemory, UnlinkedMemory
from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource, SourceType
from cherrylove.shared.application.audit_log import AuditEvent, classify, diff
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId

PLACE_FIELDS = classify(
    "place",
    Place,
    loggable={"id", "couple_id", "author_id", "deleted_at", "version", "created_at", "updated_at"},
    content={"name", "latitude", "longitude", "description"},
)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SongSnapshot:
    """A song as audited: its source flattened, so each part of it is classified on its own."""

    id: SongId
    couple_id: CoupleId
    author_id: UserId
    title: str
    source_type: SourceType
    media_id: uuid.UUID | None
    url: str | None
    provider_ref: str | None
    note: str | None
    deleted_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


SONG_FIELDS = classify(
    "song",
    SongSnapshot,
    loggable={
        "id",
        "couple_id",
        "author_id",
        "source_type",
        "media_id",
        "deleted_at",
        "version",
        "created_at",
        "updated_at",
    },
    content={"title", "url", "provider_ref", "note"},
)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MemorySnapshot:
    """A memory as audited: its media flattened, so each part of it is classified on its own."""

    id: MemoryId
    couple_id: CoupleId
    author_id: UserId
    memory_date: date
    media_kind: MediaKind
    media_id: uuid.UUID | None
    external_url: str | None
    description: str | None
    song_id: SongId | None
    place_id: PlaceId | None
    deleted_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


# `memory_date` is logged with its value: a decision of the product owner.
MEMORY_FIELDS = classify(
    "memory",
    MemorySnapshot,
    loggable={
        "id",
        "couple_id",
        "author_id",
        "memory_date",
        "media_kind",
        "media_id",
        "song_id",
        "place_id",
        "deleted_at",
        "version",
        "created_at",
        "updated_at",
    },
    content={"external_url", "description"},
)

REJECTIONS = (NotAuthor, NotFound, EntityDeleted)
# Of the entities that hold a file and links: songs and memories.
FILE_REJECTIONS = (*REJECTIONS, MediaRejected)
LINK_FIELD_CODES = ("invalid_reference", "invalid_media")


def _snapshot(entity: Place | Song | SongSource | Memory) -> dict[str, object]:
    return {field.name: getattr(entity, field.name) for field in dataclasses.fields(entity)}


def _song_snapshot(song: Song) -> dict[str, object]:
    # `diff` refuses a name that `SongSnapshot` lacks, so a new field cannot reach the log unclassified.
    values, source = _snapshot(song), _snapshot(song.source)
    del values["source"]
    values["source_type"] = source.pop("type")
    return values | source


def _memory_snapshot(memory: Memory) -> dict[str, object]:
    values = _snapshot(memory)
    del values["media"]
    media = memory.media
    return values | {"media_kind": media.kind, "media_id": media.media_id, "external_url": media.external_url}


def memory_change(action: str, actor: Actor, before: Memory | None, after: Memory) -> AuditEvent:
    previous = None if before is None else _memory_snapshot(before)
    return AuditEvent(
        action=action,
        actor=actor,
        entity_type="memory",
        entity_id=after.id.value,
        changes=diff(MEMORY_FIELDS, previous, _memory_snapshot(after)),
    )


def memory_viewed(actor: Actor, memory: Memory) -> AuditEvent:
    return AuditEvent(action="memory.viewed", actor=actor, entity_type="memory", entity_id=memory.id.value)


def place_change(action: str, actor: Actor, before: Place | None, after: Place) -> AuditEvent:
    return AuditEvent(
        action=action,
        actor=actor,
        entity_type="place",
        entity_id=after.id.value,
        changes=diff(PLACE_FIELDS, None if before is None else _snapshot(before), _snapshot(after)),
    )


def place_viewed(actor: Actor, place: Place) -> AuditEvent:
    return AuditEvent(action="place.viewed", actor=actor, entity_type="place", entity_id=place.id.value)


def song_change(action: str, actor: Actor, before: Song | None, after: Song) -> AuditEvent:
    previous = None if before is None else _song_snapshot(before)
    return AuditEvent(
        action=action,
        actor=actor,
        entity_type="song",
        entity_id=after.id.value,
        changes=diff(SONG_FIELDS, previous, _song_snapshot(after)),
    )


def song_viewed(actor: Actor, song: Song) -> AuditEvent:
    return AuditEvent(action="song.viewed", actor=actor, entity_type="song", entity_id=song.id.value)


def memory_unlinked(actor: Actor, memory: UnlinkedMemory, link: str, target: uuid.UUID) -> AuditEvent:
    """`memory.updated` by whoever deletes the place or song, who may not be the memory's author
    (REQ-F-PLACE-05, REQ-F-SONG-08).
    """
    return AuditEvent(
        action="memory.updated",
        actor=actor,
        entity_type="memory",
        entity_id=memory.memory_id,
        changes={
            link: {"from": str(target), "to": None},
            "version": {"from": memory.version, "to": memory.version + 1},
        },
    )


def memory_linked(actor: Actor, memory: LockedMemory, song_id: uuid.UUID) -> AuditEvent:
    """`memory.updated` by a link made from the song side (REQ-F-SONG-07)."""
    previous = None if memory.song_id is None else str(memory.song_id)
    return AuditEvent(
        action="memory.updated",
        actor=actor,
        entity_type="memory",
        entity_id=memory.memory_id,
        changes={
            "song_id": {"from": previous, "to": str(song_id)},
            "version": {"from": memory.version, "to": memory.version + 1},
        },
    )
