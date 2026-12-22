"""Today's cards (IMPL-API-001 F3.5; REQ-F-CARD-01..04, ADR-011 §1, ADR-014 §4, DEC-054/056/058)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cherrylove.cards.application.queries.today import GetTodayCards, TodayCards, day_bounds
from cherrylove.cards.domain.card import Card, CardId
from cherrylove.cards.infrastructure.draw import Sha256CardDraw
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.cache import InMemoryCache
from tests.fakes.cards import InMemoryCardReader, InMemoryCardRepository
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))
BOGOTA = "America/Bogota"


def _actor(tail: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, tail))
    return InMemoryActorResolver(Membership(user_id, COUPLE, "es")).resolve(user_id)


AUTHOR, PARTNER = _actor(2), _actor(3)


@dataclass
class World:
    zone: str = BOGOTA
    seq: int = 0
    clock: FixedClock = field(default_factory=FixedClock)
    rows: InMemoryCardRepository = field(default_factory=InMemoryCardRepository)
    cache: InMemoryCache = field(default_factory=InMemoryCache)
    audit: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)

    def card(self, published_at: datetime | None, *, tail: int = 0, deleted: bool = False) -> CardId:
        card_id = CardId(uuid7_at(DEFAULT_NOW, 100 + tail + len(self.rows.rows) * 1000))
        self.rows.add(
            Card(
                id=card_id,
                couple_id=COUPLE,
                author_id=AUTHOR.user_id,
                body="te quiero",
                publish_at=published_at or DEFAULT_NOW,
                published_at=published_at,
                deleted_at=DEFAULT_NOW if deleted else None,
                version=1,
                created_at=DEFAULT_NOW,
                updated_at=DEFAULT_NOW,
            )
        )
        self.seq += 1
        return card_id

    def today(self, actor: Actor = AUTHOR) -> TodayCards:
        query = GetTodayCards(
            self.clock,
            lambda _: ZoneInfo(self.zone),
            lambda _: self.seq,
            InMemoryCardReader(self.rows),
            Sha256CardDraw(),
            self.cache,
            self.audit,
        )
        return query.execute(actor)


def _ids(result: TodayCards) -> list[CardId]:
    return [card.id for card in result.cards]


def _utc(month: int, day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


@pytest.mark.req("REQ-F-CARD-04")
@pytest.mark.parametrize(
    ("zone", "day", "start", "end"),
    [
        (BOGOTA, date(2026, 11, 18), _utc(11, 18, 5), _utc(11, 19, 5)),
        # Local 00:00 does not exist: the clocks jump to 01:00.
        ("America/Santiago", date(2026, 9, 6), _utc(9, 6, 4), _utc(9, 7, 3)),
        ("Europe/Madrid", date(2026, 3, 29), _utc(3, 28, 23), _utc(3, 29, 22)),
        ("Europe/Madrid", date(2026, 10, 25), _utc(10, 24, 22), _utc(10, 25, 23)),
    ],
    ids=["bogota", "santiago-spring", "23-hours", "25-hours"],
)
def test_day_bounds_are_the_local_midnights(zone: str, day: date, start: datetime, end: datetime) -> None:
    assert day_bounds(day, ZoneInfo(zone)) == (start, end)


@pytest.mark.req("REQ-F-CARD-04")
@pytest.mark.parametrize(
    ("zone", "midnight"),
    [
        (BOGOTA, _utc(11, 19, 5)),
        ("America/Santiago", _utc(9, 6, 4)),
        ("Europe/Madrid", _utc(3, 29, 22)),
        ("Europe/Madrid", _utc(10, 25, 23)),
    ],
    ids=["bogota", "santiago-spring", "after-23-hours", "after-25-hours"],
)
def test_today_rolls_over_at_the_couples_midnight(zone: str, midnight: datetime) -> None:
    world = World(zone=zone)
    just_before = world.card(midnight - timedelta(seconds=1))
    at_midnight = world.card(midnight)

    world.clock.current = midnight - timedelta(seconds=1)
    assert (world.today().mode, _ids(world.today())) == ("today", [just_before])

    world.clock.current = midnight
    assert (world.today().mode, _ids(world.today())) == ("today", [at_midnight])


@pytest.mark.req("REQ-F-CARD-01")
def test_todays_cards_go_oldest_first_then_by_id_and_hide_the_rest() -> None:
    world = World()
    later = world.card(DEFAULT_NOW)
    second = world.card(DEFAULT_NOW - timedelta(hours=1), tail=2)
    first = world.card(DEFAULT_NOW - timedelta(hours=2))
    tied = world.card(DEFAULT_NOW - timedelta(hours=1), tail=1)
    world.card(None)
    world.card(DEFAULT_NOW, deleted=True)
    world.card(DEFAULT_NOW - timedelta(days=30))

    expected = [first, *sorted([second, tied], key=lambda card_id: card_id.value), later]
    assert world.today().mode == "today"
    assert _ids(world.today()) == _ids(world.today(PARTNER)) == expected


@pytest.mark.req("REQ-F-CARD-02")
def test_the_past_card_is_the_same_for_both_partners_all_day_and_changes_between_days() -> None:
    world = World()
    pool = [world.card(DEFAULT_NOW - timedelta(days=age)) for age in range(1, 11)]

    first = world.today()
    assert first.mode == "random_past"
    assert len(first.cards) == 1
    assert first.cards[0].id in pool
    world.cache.values.clear()  # drawn again, not read back
    world.clock.advance(timedelta(hours=1))
    assert _ids(world.today(PARTNER)) == _ids(first)

    drawn = set()
    for _ in range(10):
        world.clock.advance(timedelta(days=1))
        drawn.update(_ids(world.today()))
    assert len(drawn) > 1


@pytest.mark.req("REQ-F-CARD-02")
def test_a_couple_without_published_cards_gets_an_empty_list_and_no_audit_event() -> None:
    world = World()
    world.card(None)
    assert world.today() == TodayCards("random_past", ())
    assert world.today() == TodayCards("random_past", ())
    assert world.cache.computed == 1
    assert world.audit.events == []


@pytest.mark.req("REQ-F-CARD-01")
def test_a_card_published_today_wins_over_the_past_ones() -> None:
    world = World()
    world.card(DEFAULT_NOW - timedelta(days=3))
    assert world.today().mode == "random_past"

    fresh = world.card(DEFAULT_NOW)
    assert (world.today().mode, _ids(world.today())) == ("today", [fresh])


@pytest.mark.req("REQ-F-LOG-01")
def test_each_card_shown_is_one_view_event_without_content() -> None:
    world = World()
    shown = [world.card(DEFAULT_NOW - timedelta(minutes=minutes)) for minutes in (2, 1)]
    world.today(PARTNER)
    assert [(event.action, event.actor, event.entity_id, dict(event.changes)) for event in world.audit.events] == [
        ("card.viewed", PARTNER, card_id.value, {}) for card_id in shown
    ]


@pytest.mark.req("REQ-N-PERF-04")
def test_the_cache_keeps_ids_only_under_a_key_with_date_and_seq() -> None:
    world = World()
    card_id = world.card(DEFAULT_NOW)
    world.today()
    key = f"cards:today:{COUPLE.value}:2026-11-18:1"
    assert world.cache.values == {key: f'{{"mode": "today", "ids": ["{card_id}"]}}'}
    assert world.cache.ttls[key] == timedelta(hours=24)


@pytest.mark.req("REQ-N-PERF-04")
@pytest.mark.parametrize("entry", ["null", "[]", '{"mode": "x", "ids": []}', '{"mode": "today", "ids": ["x"]}'])
def test_a_malformed_entry_is_a_miss(entry: str) -> None:
    world = World()
    card_id = world.card(DEFAULT_NOW)
    world.cache.values[f"cards:today:{COUPLE.value}:2026-11-18:1"] = entry
    assert _ids(world.today()) == [card_id]
    assert world.cache.values == {}


@pytest.mark.req("REQ-N-PERF-04")
def test_the_seq_is_read_before_the_cards() -> None:
    calls: list[str] = []

    class Reader(InMemoryCardReader):
        def ids_published_between(self, couple_id: CoupleId, start: datetime, end: datetime) -> list[CardId]:
            calls.append("cards")
            return super().ids_published_between(couple_id, start, end)

    def last_seq(_: CoupleId) -> int:
        calls.append("seq")
        return 0

    query = GetTodayCards(
        FixedClock(),
        lambda _: ZoneInfo(BOGOTA),
        last_seq,
        Reader(InMemoryCardRepository()),
        Sha256CardDraw(),
        InMemoryCache(),
        InMemoryAuditLog(),
    )
    query.execute(AUTHOR)
    assert calls == ["seq", "cards"]
