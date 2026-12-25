"""ChangeRecorder adapter on sync_state (ADR-006 §1, REQ-F-SYNC-06).

`UPDATE sync_state ... RETURNING last_seq` takes the couple's row lock until the use-case transaction ends,
so concurrent writers of one couple get consecutive seq values and commit in seq order: a pull cursor never
skips a change that commits later with a smaller seq.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from django.db import connections
from django.db.backends.utils import CursorWrapper

from cherrylove.shared.application.change_recorder import ChangedEntity, EntityType
from cherrylove.shared.domain.ids import CoupleId, UserId

NEXT_SEQ = "UPDATE sync_state SET last_seq = last_seq + %s WHERE couple_id = %s RETURNING last_seq"
UPSERT_INDEX = """
INSERT INTO sync_entity_index (couple_id, entity_type, entity_id, seq, author_id)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (couple_id, entity_type, entity_id) DO UPDATE SET seq = EXCLUDED.seq, author_id = EXCLUDED.author_id
"""
# The first parameter of seq is the value before the reserved block; ordinality starts at 1.
UPSERT_INDEX_MANY = """
INSERT INTO sync_entity_index (couple_id, entity_type, entity_id, seq, author_id)
SELECT %s, %s, changed.entity_id, %s + changed.ordinality, changed.author_id
FROM unnest(%s::uuid[], %s::uuid[]) WITH ORDINALITY AS changed (entity_id, author_id, ordinality)
ON CONFLICT (couple_id, entity_type, entity_id) DO UPDATE SET seq = EXCLUDED.seq, author_id = EXCLUDED.author_id
"""


class MissingSyncStateError(LookupError):
    """The couple has no sync_state row: it must be created with the couple (F2.5)."""


class PostgresChangeRecorder:
    def __init__(self, using: str = "default") -> None:
        self._using = using

    def record(
        self, couple_id: CoupleId, entity_type: EntityType, entity_id: uuid.UUID, author_id: UserId | None
    ) -> None:
        with connections[self._using].cursor() as cursor:
            seq = self._reserve(cursor, couple_id, 1)
            cursor.execute(
                UPSERT_INDEX, [couple_id.value, entity_type, entity_id, seq, author_id.value if author_id else None]
            )

    def record_many(self, couple_id: CoupleId, entity_type: EntityType, entities: Sequence[ChangedEntity]) -> None:
        if not entities:
            return
        entity_ids = [entity.entity_id for entity in entities]
        if len(set(entity_ids)) != len(entity_ids):
            raise ValueError("record_many() got a repeated entity ID")
        author_ids = [entity.author_id.value if entity.author_id else None for entity in entities]
        with connections[self._using].cursor() as cursor:
            last_seq = self._reserve(cursor, couple_id, len(entities))
            cursor.execute(
                UPSERT_INDEX_MANY,
                [couple_id.value, entity_type, last_seq - len(entities), entity_ids, author_ids],
            )

    def _reserve(self, cursor: CursorWrapper, couple_id: CoupleId, count: int) -> int:
        """Takes the couple's row lock and returns the last of `count` new seq values."""
        cursor.execute(NEXT_SEQ, [count, couple_id.value])
        row = cursor.fetchone()
        if row is None:
            raise MissingSyncStateError(str(couple_id))
        return int(row[0])
