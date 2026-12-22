"""Database builders for card tests: a couple with its data key, and cards stored through the mapper."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from django.conf import settings

from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.mappers import to_columns
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.identity.infrastructure.orm import Couple, CoupleMembership, User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.clock import SystemClock
from cherrylove.shared.infrastructure.crypto.aes_gcm import AesGcmCipher, Kek
from cherrylove.shared.infrastructure.crypto.dek_store import DjangoDekStore, provision_couple_key

CREATED_AT = datetime(2026, 12, 1, 12, tzinfo=UTC)
PUBLISH_AT = datetime(2027, 1, 1, 12, tzinfo=UTC)


def card_cipher() -> AesGcmCipher:
    return AesGcmCipher(DjangoDekStore(), Kek.from_base64(settings.KEK), SystemClock())


def make_user(email: str) -> User:
    return User.objects.create_user(email, "correct horse battery", name=email.split("@", maxsplit=1)[0])


def make_couple(*users: User) -> Couple:
    couple = Couple.objects.create()
    for slot, user in enumerate(users, start=1):
        CoupleMembership.objects.create(couple=couple, user=user, slot=slot)
    provision_couple_key(DjangoDekStore(), Kek.from_base64(settings.KEK), CoupleId(couple.id))
    return couple


def make_card(
    couple: Couple,
    author: User,
    *,
    body: str = "see you tonight",
    publish_at: datetime = PUBLISH_AT,
    published_at: datetime | None = None,
    deleted_at: datetime | None = None,
) -> Card:
    card = Card(
        id=CardId(uuid.uuid7()),
        couple_id=CoupleId(couple.id),
        author_id=UserId(author.id),
        body=body,
        publish_at=publish_at,
        published_at=published_at,
        deleted_at=deleted_at,
        version=1,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )
    columns = cast("dict[str, Any]", to_columns(card, card_cipher()))
    CardRow(**columns).save(force_insert=True)
    return card
