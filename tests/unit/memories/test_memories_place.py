"""Place entity rules (REQ-F-PLACE-01/05, ADR-005 §4)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.domain.errors import EntityDeleted, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

AUTHOR = UserId(uuid7_at(DEFAULT_NOW, 2))
PARTNER = UserId(uuid7_at(DEFAULT_NOW, 3))
LATER = DEFAULT_NOW + timedelta(hours=1)


def _place(*, description: str | None = "the bench") -> Place:
    return Place.create(
        id=PlaceId(uuid7_at(DEFAULT_NOW, 10)),
        couple_id=CoupleId(uuid7_at(DEFAULT_NOW, 1)),
        author_id=AUTHOR,
        name="Parque del Perro",
        latitude=Decimal("3.43720049"),
        longitude=Decimal("-76.5413"),
        description=description,
        now=DEFAULT_NOW,
    )


def _edit(place: Place, user_id: UserId = AUTHOR, *, latitude: str = "3.4372", description: str | None = None) -> Place:
    return place.edit(
        user_id,
        name=place.name,
        latitude=Decimal(latitude),
        longitude=place.longitude,
        description=description,
        now=LATER,
    )


@pytest.mark.req("REQ-F-PLACE-01")
def test_a_new_place_rounds_coordinates_and_drops_an_empty_description() -> None:
    place = _place(description="")
    assert (str(place.latitude), str(place.longitude)) == ("3.437200", "-76.541300")
    assert (place.description, place.version, place.deleted_at) == (None, 1, None)


@pytest.mark.req("REQ-F-PLACE-05")
def test_an_edit_replaces_the_record_and_only_a_difference_counts() -> None:
    place = _place()
    assert _edit(place, latitude="3.4372001", description="the bench") is place
    edited = _edit(place)
    assert (edited.description, edited.updated_at) == (None, LATER)


@pytest.mark.req("REQ-F-PLACE-05")
def test_delete_is_a_tombstone_that_repeats_without_effect() -> None:
    deleted = _place().delete(AUTHOR, now=LATER)
    assert (deleted.deleted_at, deleted.updated_at, deleted.name) == (LATER, LATER, "Parque del Perro")
    assert deleted.delete(AUTHOR, now=LATER) is deleted
    with pytest.raises(EntityDeleted):
        _edit(deleted)


@pytest.mark.req("REQ-N-SEC-01")
def test_the_partner_sees_a_live_place_but_may_not_write_it() -> None:
    place = _place()
    assert place.is_visible_to(PARTNER)
    with pytest.raises(NotAuthor):
        _edit(place, PARTNER)
    with pytest.raises(NotAuthor):
        place.delete(PARTNER, now=LATER)
    deleted = replace(place, deleted_at=LATER)
    assert (deleted.is_visible_to(AUTHOR), deleted.is_visible_to(PARTNER)) == (True, False)
    with pytest.raises(NotFound):
        _edit(deleted, PARTNER)
    with pytest.raises(NotFound):
        deleted.delete(PARTNER, now=LATER)
