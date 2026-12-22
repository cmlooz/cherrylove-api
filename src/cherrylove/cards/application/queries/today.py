"""Today's cards, or one past card drawn for the day (REQ-F-CARD-01..04, ADR-011 §1, ADR-014 §4).

"Today" is the civil date in the couple's timezone. The cache keeps only the decision (mode and card IDs);
bodies are loaded after it, in one batch.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from cherrylove.cards.application.audit import card_viewed
from cherrylove.cards.application.ports import CardDraw, CardReader
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.cache import SAFETY_TTL, Cache, Cacheable
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.clock import Clock
from cherrylove.shared.domain.ids import CoupleId

type Mode = Literal["today", "random_past"]

MODES: tuple[Mode, ...] = ("today", "random_past")
CARD_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


@dataclass(frozen=True, slots=True)
class TodayCards:
    mode: Mode
    cards: tuple[Card, ...]


@dataclass(frozen=True, slots=True)
class _Selection:
    mode: Mode
    card_ids: tuple[CardId, ...]

    def to_cache(self) -> Cacheable:
        return {"mode": self.mode, "ids": [str(card_id) for card_id in self.card_ids]}

    @classmethod
    def from_cache(cls, value: Cacheable) -> _Selection | None:
        """None for anything but what `to_cache` writes."""
        if not isinstance(value, Mapping):
            return None
        mode = next((known for known in MODES if known == value.get("mode")), None)
        ids = value.get("ids")
        if mode is None or not isinstance(ids, list):
            return None
        texts = [item for item in ids if isinstance(item, str) and CARD_ID.fullmatch(item)]
        if len(texts) != len(ids):
            return None
        return cls(mode, tuple(CardId(uuid.UUID(text)) for text in texts))


def day_bounds(day: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """`[start, end)` of a civil date in UTC, so a day may last 23 or 25 hours.

    A local midnight skipped by a DST change resolves to the instant of the change (`fold=0`).
    """
    start, end = (
        datetime.combine(each, time(), tzinfo=zone).astimezone(UTC) for each in (day, day + timedelta(days=1))
    )
    return start, end


@dataclass(frozen=True, slots=True)
class GetTodayCards:
    clock: Clock
    timezone_of: Callable[[CoupleId], ZoneInfo]
    last_seq: Callable[[CoupleId], int]
    reader: CardReader
    draw: CardDraw
    cache: Cache
    audit: AuditLog

    def execute(self, actor: Actor) -> TodayCards:
        couple_id = actor.couple_id
        zone = self.timezone_of(couple_id)
        day = self.clock.now().astimezone(zone).date()
        # seq before the cards: the other order could store old IDs under a new key.
        key = f"cards:today:{couple_id.value}:{day.isoformat()}:{self.last_seq(couple_id)}"
        selection = self._cached_selection(key, couple_id, day, zone)
        cards = tuple(self.reader.get_published(couple_id, selection.card_ids))
        for card in cards:
            self.audit.record(card_viewed(actor, card))
        return TodayCards(selection.mode, cards)

    def _cached_selection(self, key: str, couple_id: CoupleId, day: date, zone: ZoneInfo) -> _Selection:
        def compute() -> Cacheable:
            return self._select(couple_id, day, zone).to_cache()

        selection = _Selection.from_cache(self.cache.get_or_compute(key, compute, ttl=SAFETY_TTL))
        if selection is None:  # malformed entry: a miss, and the next request stores it again
            self.cache.delete(key)
            selection = self._select(couple_id, day, zone)
        return selection

    def _select(self, couple_id: CoupleId, day: date, zone: ZoneInfo) -> _Selection:
        start, end = day_bounds(day, zone)
        published_today = self.reader.ids_published_between(couple_id, start, end)
        if published_today:
            return _Selection("today", tuple(published_today))
        pool_size = self.reader.count_published_before(couple_id, start)
        if pool_size == 0:
            return _Selection("random_past", ())  # DEC-056
        position = self.draw.position(couple_id, day, pool_size)
        drawn = self.reader.id_published_before(couple_id, start, position)
        return _Selection("random_past", () if drawn is None else (drawn,))
