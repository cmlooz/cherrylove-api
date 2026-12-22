"""Row <-> entity mapping: the only place a card body is encrypted or decrypted (ADR-009 §3, REQ-N-SEC-05)."""

from __future__ import annotations

import uuid

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.shared.application.cipher import Cipher, FieldLocation
from cherrylove.shared.domain.ids import CoupleId, UserId


def _body_location(card_id: uuid.UUID) -> FieldLocation:
    return FieldLocation("card", card_id, "body")


def to_domain(row: CardRow, cipher: Cipher) -> Card:
    couple_id = CoupleId(row.couple_id)
    return Card(
        id=CardId(row.id),
        couple_id=couple_id,
        author_id=UserId(row.author_id),
        body=cipher.decrypt(couple_id, _body_location(row.id), bytes(row.body_enc)),
        publish_at=row.publish_at,
        published_at=row.published_at,
        deleted_at=row.deleted_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_columns(card: Card, cipher: Cipher) -> dict[str, object]:
    return {
        "id": card.id.value,
        "couple_id": card.couple_id.value,
        "author_id": card.author_id.value,
        "body_enc": cipher.encrypt(card.couple_id, _body_location(card.id.value), card.body),
        "publish_at": card.publish_at,
        "published_at": card.published_at,
        "deleted_at": card.deleted_at,
        "version": card.version,
        "created_at": card.created_at,
        "updated_at": card.updated_at,
    }
