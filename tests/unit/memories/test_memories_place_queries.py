"""Place list and detail (REQ-F-PLACE-02/03)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from cherrylove.memories.application.queries.places import GetPlace, ListPlaces
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.application.pagination import PageRequest
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import DEFAULT_NOW, uuid7_at
from tests.fakes.memories import InMemoryMemoryLinks, InMemoryPlaceReader, InMemoryPlaceRepository, LinkedMemory

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))


def _actor(tail: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, tail))
    return InMemoryActorResolver(Membership(user_id, COUPLE, "es")).resolve(user_id)


AUTHOR, PARTNER = _actor(2), _actor(3)


def _place(rows: InMemoryPlaceRepository, tail: int, *, deleted: bool = False) -> Place:
    place = Place.create(
        id=PlaceId(uuid7_at(DEFAULT_NOW, tail)),
        couple_id=COUPLE,
        author_id=AUTHOR.user_id,
        name="somewhere",
        latitude=Decimal(1),
        longitude=Decimal(2),
        description=None,
        now=DEFAULT_NOW,
    )
    if deleted:
        place = place.delete(AUTHOR.user_id, now=DEFAULT_NOW)
    rows.add(place)
    return place


def _memory(links: InMemoryMemoryLinks, tail: int, place: Place, actor: Actor, day: int) -> LinkedMemory:
    return links.add(
        LinkedMemory(uuid7_at(DEFAULT_NOW, tail), COUPLE, actor.user_id, place.id, memory_date=date(2026, 10, day))
    )


@pytest.mark.req("REQ-F-PLACE-02")
@pytest.mark.parametrize(("limit", "pages"), [(2, [2, 2, 1]), (5, [5]), (6, [5])])
def test_live_places_page_by_id_descending(limit: int, pages: list[int]) -> None:
    rows, links = InMemoryPlaceRepository(), InMemoryMemoryLinks()
    places = [_place(rows, tail) for tail in range(10, 15)]
    _place(rows, 20, deleted=True)
    _memory(links, 30, places[0], AUTHOR, 1)
    _memory(links, 31, places[0], PARTNER, 2)
    query = ListPlaces(InMemoryPlaceReader(rows, links))

    seen: list[tuple[PlaceId, int]] = []
    sizes: list[int] = []
    position = None
    while True:
        page = query.execute(PARTNER, PageRequest(position, limit))
        seen += [(item.place.id, item.memory_count) for item in page.results]
        sizes.append(len(page.results))
        position = page.next_position
        if position is None:
            break

    assert sizes == pages
    assert seen == [(place.id, 2 if place is places[0] else 0) for place in reversed(places)]


@pytest.mark.req("REQ-F-PLACE-03")
def test_the_detail_lists_memories_in_gallery_order_and_records_the_view() -> None:
    rows, links, audit = InMemoryPlaceRepository(), InMemoryMemoryLinks(), InMemoryAuditLog()
    place = _place(rows, 10)
    older = _memory(links, 40, place, AUTHOR, 1)
    newer = _memory(links, 30, place, PARTNER, 2)
    query = GetPlace(InMemoryPlaceReader(rows, links), audit)

    for actor in (AUTHOR, PARTNER):
        detail = query.execute(actor, place.id.value)
        assert (detail.memory_ids, detail.memory_count) == ([newer.id, older.id], 2)

    assert [(event.action, event.actor) for event in audit.events] == [
        ("place.viewed", AUTHOR),
        ("place.viewed", PARTNER),
    ]


@pytest.mark.req("REQ-N-SEC-01")
def test_a_tombstone_is_not_found_even_for_its_author() -> None:
    rows, audit = InMemoryPlaceRepository(), InMemoryAuditLog()
    place = _place(rows, 10, deleted=True)
    query = GetPlace(InMemoryPlaceReader(rows, InMemoryMemoryLinks()), audit)
    for actor in (AUTHOR, PARTNER):
        with pytest.raises(NotFound):
            query.execute(actor, place.id.value)
    assert audit.events == []
