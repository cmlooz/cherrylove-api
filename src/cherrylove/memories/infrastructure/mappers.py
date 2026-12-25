"""Row <-> entity mapping: the only place a place description is encrypted or decrypted (ADR-009 §3,
REQ-N-SEC-05).
"""

from __future__ import annotations

import uuid

from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.shared.application.cipher import Cipher, FieldLocation
from cherrylove.shared.domain.ids import CoupleId, UserId


def _description_location(place_id: uuid.UUID) -> FieldLocation:
    return FieldLocation("place", place_id, "description")


def place_to_domain(row: PlaceRow, cipher: Cipher) -> Place:
    couple_id = CoupleId(row.couple_id)
    description = None
    if row.description_enc is not None:
        description = cipher.decrypt(couple_id, _description_location(row.id), bytes(row.description_enc))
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
    description = None
    if place.description is not None:
        location = _description_location(place.id.value)
        description = cipher.encrypt(place.couple_id, location, place.description)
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
