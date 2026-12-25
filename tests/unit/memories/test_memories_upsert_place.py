"""Upsert place use case (REQ-F-PLACE-01/05, REQ-F-SYNC-03/05)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from cherrylove.memories.application.commands.upsert_place import UpsertPlace, UpsertPlaceCommand
from cherrylove.memories.domain.place import PlaceId
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import EntityDeleted, FieldError, NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import InMemoryMemoryLinks, InMemoryPlaceReader, InMemoryPlaceRepository, LinkedMemory
from tests.fakes.unit_of_work import InMemoryUnitOfWork

PLACE = uuid7_at(DEFAULT_NOW, 100)
NAME = "our secret corner"


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        self.places = InMemoryPlaceRepository()
        self.memories = InMemoryMemoryLinks()
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = UpsertPlace(
            InMemoryUnitOfWork(),
            FixedClock(),
            self.places,
            InMemoryPlaceReader(self.places, self.memories),
            self.changes,
            self.audit,
        )


def _command(actor: Actor = AUTHOR, *, place_id: uuid.UUID = PLACE, latitude: str = "3.4372") -> UpsertPlaceCommand:
    return UpsertPlaceCommand(
        actor=actor, place_id=place_id, name=NAME, latitude=Decimal(latitude), longitude=Decimal("-76.5413")
    )


@pytest.mark.req("REQ-F-PLACE-01")
def test_create_records_one_change_and_one_event_without_content() -> None:
    world = World()
    result = world.use_case.execute(_command())
    assert (result.created, result.detail.memory_ids, result.detail.place.version) == (True, [], 1)
    [change] = world.changes.changes
    assert (change.entity_type, change.entity_id, change.author_id) == ("place", PLACE, AUTHOR.user_id)
    [event] = world.audit.events
    assert event.action == "place.created"
    assert NAME not in repr(event)
    assert "3.4372" not in repr(event)


@pytest.mark.req("REQ-F-PLACE-05")
def test_an_edit_bumps_the_version_and_returns_the_memories() -> None:
    world = World()
    world.use_case.execute(_command())
    memory = world.memories.add(
        LinkedMemory(uuid7_at(DEFAULT_NOW, 7), PARTNER.couple_id, PARTNER.user_id, PlaceId(PLACE))
    )
    result = world.use_case.execute(_command(latitude="4"))
    assert (result.created, result.detail.place.version, result.detail.memory_ids) == (False, 2, [memory.id])
    assert [event.action for event in world.audit.events] == ["place.created", "place.updated"]
    assert world.audit.events[1].changes["latitude"] == {"changed": True}
    assert len(world.changes.changes) == 2


@pytest.mark.req("REQ-F-SYNC-05")
@pytest.mark.parametrize("latitude", ["3.4372", "3.43720004"], ids=["same", "same-after-rounding"])
def test_a_repeated_write_has_no_effect(latitude: str) -> None:
    world = World()
    world.use_case.execute(_command())
    result = world.use_case.execute(_command(latitude=latitude))
    assert (result.created, result.detail.place.version) == (False, 1)
    assert (len(world.changes.changes), len(world.audit.events)) == (1, 1)


@pytest.mark.req("REQ-F-PLACE-01")
def test_an_edit_audits_the_new_version() -> None:
    world = World()
    world.use_case.execute(_command())
    world.use_case.execute(_command(latitude="4"))
    assert world.audit.events[1].changes["version"] == {"from": 1, "to": 2}


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(
    ("deleted", "actor", "error"),
    [
        (False, PARTNER, NotAuthor),
        (False, STRANGER, NotFound),
        (True, AUTHOR, EntityDeleted),
        (True, PARTNER, NotFound),
    ],
    ids=["partner", "another-couple", "own-tombstone", "partner-tombstone"],
)
def test_a_rejected_write_is_audited(deleted: bool, actor: Actor, error: type[Exception]) -> None:
    world = World()
    world.use_case.execute(_command())
    if deleted:
        place_id = PlaceId(PLACE)
        world.places.rows[place_id] = replace(world.places.rows[place_id], deleted_at=DEFAULT_NOW)
    with pytest.raises(error):
        world.use_case.execute(_command(actor, latitude="4"))
    [event] = world.audit.rejected
    assert (event.entity_type, event.outcome, event.entity_id) == ("place", "rejected", PLACE)
    assert (len(world.changes.changes), len(world.audit.events)) == (1, 1)


@pytest.mark.req("REQ-F-SYNC-03")
def test_an_id_that_is_not_a_uuid7_is_a_format_error_and_is_not_audited() -> None:
    world = World()
    with pytest.raises(FieldError) as raised:
        world.use_case.execute(_command(place_id=uuid.uuid4()))
    assert (raised.value.pointer, raised.value.field_code) == ("/place_id", "invalid_uuid_version")
    assert (world.audit.rejected, world.places.rows) == ([], {})
