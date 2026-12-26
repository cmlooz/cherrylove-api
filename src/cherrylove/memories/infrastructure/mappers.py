"""Row <-> entity mapping: the only place a place or memory description or a song note is encrypted or
decrypted (ADR-009 §3, REQ-N-SEC-05).
"""

from __future__ import annotations

import uuid
from collections.abc import Buffer

from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryId, MemoryMedia
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.memories.domain.song_source import SongSource, SourceType
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.application.cipher import Cipher, FieldLocation
from cherrylove.shared.domain.ids import CoupleId, UserId


def _description_location(place_id: uuid.UUID) -> FieldLocation:
    return FieldLocation("place", place_id, "description")


def _note_location(song_id: uuid.UUID) -> FieldLocation:
    return FieldLocation("song", song_id, "note")


def _memory_location(memory_id: uuid.UUID) -> FieldLocation:
    return FieldLocation("memory", memory_id, "description")


def _decrypted(cipher: Cipher, couple_id: CoupleId, location: FieldLocation, blob: Buffer | None) -> str | None:
    return None if blob is None else cipher.decrypt(couple_id, location, bytes(blob))


def _encrypted(cipher: Cipher, couple_id: CoupleId, location: FieldLocation, text: str | None) -> bytes | None:
    return None if text is None else cipher.encrypt(couple_id, location, text)


def place_to_domain(row: PlaceRow, cipher: Cipher) -> Place:
    couple_id = CoupleId(row.couple_id)
    description = _decrypted(cipher, couple_id, _description_location(row.id), row.description_enc)
    return Place(
        id=PlaceId(row.id),
        couple_id=couple_id,
        author_id=UserId(row.author_id),
        name=row.name,
        latitude=row.latitude,
        longitude=row.longitude,
        description=description,
        deleted_at=row.deleted_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def place_to_columns(place: Place, cipher: Cipher) -> dict[str, object]:
    location = _description_location(place.id.value)
    description = _encrypted(cipher, place.couple_id, location, place.description)
    return {
        "id": place.id.value,
        "couple_id": place.couple_id.value,
        "author_id": place.author_id.value,
        "name": place.name,
        "latitude": place.latitude,
        "longitude": place.longitude,
        "description_enc": description,
        "deleted_at": place.deleted_at,
        "version": place.version,
        "created_at": place.created_at,
        "updated_at": place.updated_at,
    }


def song_to_domain(row: SongRow, cipher: Cipher) -> Song:
    couple_id = CoupleId(row.couple_id)
    return Song(
        id=SongId(row.id),
        couple_id=couple_id,
        author_id=UserId(row.author_id),
        title=row.title,
        source=SongSource(SourceType(row.source_type), row.media_id, row.url, row.provider_ref),
        note=_decrypted(cipher, couple_id, _note_location(row.id), row.note_enc),
        deleted_at=row.deleted_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def song_to_columns(song: Song, cipher: Cipher) -> dict[str, object]:
    return {
        "id": song.id.value,
        "couple_id": song.couple_id.value,
        "author_id": song.author_id.value,
        "title": song.title,
        "source_type": song.source.type.value,
        "media_id": song.source.media_id,
        "url": song.source.url,
        "provider_ref": song.source.provider_ref,
        "note_enc": _encrypted(cipher, song.couple_id, _note_location(song.id.value), song.note),
        "deleted_at": song.deleted_at,
        "version": song.version,
        "created_at": song.created_at,
        "updated_at": song.updated_at,
    }


def memory_to_domain(row: MemoryRow, cipher: Cipher) -> Memory:
    couple_id = CoupleId(row.couple_id)
    return Memory(
        id=MemoryId(row.id),
        couple_id=couple_id,
        author_id=UserId(row.author_id),
        memory_date=row.memory_date,
        media=MemoryMedia(MediaKind(row.media_kind), row.media_id, row.external_url),
        description=_decrypted(cipher, couple_id, _memory_location(row.id), row.description_enc),
        song_id=None if row.song_id is None else SongId(row.song_id),
        place_id=None if row.place_id is None else PlaceId(row.place_id),
        deleted_at=row.deleted_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def memory_to_columns(memory: Memory, cipher: Cipher) -> dict[str, object]:
    location = _memory_location(memory.id.value)
    return {
        "id": memory.id.value,
        "couple_id": memory.couple_id.value,
        "author_id": memory.author_id.value,
        "memory_date": memory.memory_date,
        "media_kind": memory.media.kind.value,
        "media_id": memory.media.media_id,
        "external_url": memory.media.external_url,
        "description_enc": _encrypted(cipher, memory.couple_id, location, memory.description),
        "song_id": None if memory.song_id is None else memory.song_id.value,
        "place_id": None if memory.place_id is None else memory.place_id.value,
        "deleted_at": memory.deleted_at,
        "version": memory.version,
        "created_at": memory.created_at,
        "updated_at": memory.updated_at,
    }
