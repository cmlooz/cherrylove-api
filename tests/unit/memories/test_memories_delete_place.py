"""Delete place use case (REQ-F-PLACE-05, REQ-F-SYNC-05)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from cherrylove.memories.application.commands.delete_place import DeletePlace
from cherrylove.memories.domain.place import Place, PlaceId
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.errors import NotAuthor, NotFound
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.actor import InMemoryActorResolver
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.change_recorder import InMemoryChangeRecorder
from tests.fakes.clock import DEFAULT_NOW, FixedClock, uuid7_at
from tests.fakes.memories import InMemoryMemoryLinks, InMemoryPlaceRepository, LinkedMemory
from tests.fakes.unit_of_work import InMemoryUnitOfWork

PLACE = PlaceId(uuid7_at(DEFAULT_NOW, 100))
MINE, THEIRS = uuid7_at(DEFAULT_NOW, 7), uuid7_at(DEFAULT_NOW, 8)


def _actor(couple: int, user: int) -> Actor:
    user_id = UserId(uuid7_at(DEFAULT_NOW, user))
    membership = Membership(user_id, CoupleId(uuid7_at(DEFAULT_NOW, couple)), "es")
    return InMemoryActorResolver(membership).resolve(user_id)


AUTHOR, PARTNER, STRANGER = _actor(1, 2), _actor(1, 3), _actor(4, 5)


class World:
    def __init__(self) -> None:
        place = Place.create(
            id=PLACE,
            couple_id=AUTHOR.couple_id,
            author_id=AUTHOR.user_id,
            name="our secret corner",
            latitude=Decimal("3.4372"),
            longitude=Decimal("-76.5413"),
            description=None,
            now=DEFAULT_NOW,
        )
        self.places = InMemoryPlaceRepository({place.id: place})
        self.memories = InMemoryMemoryLinks()
        self.memories.add(LinkedMemory(THEIRS, AUTHOR.couple_id, PARTNER.user_id, PLACE, version=4))
        self.memories.add(LinkedMemory(MINE, AUTHOR.couple_id, AUTHOR.user_id, PLACE))
        self.changes = InMemoryChangeRecorder()
        self.audit = InMemoryAuditLog()
        self.use_case = DeletePlace(
            InMemoryUnitOfWork(), FixedClock(), self.places, self.memories, self.changes, self.audit
        )


@pytest.mark.req("REQ-F-PLACE-05")
def test_delete_unlinks_the_memories_of_both_partners() -> None:
    world = World()
    world.use_case.execute(AUTHOR, PLACE.value)
    place = world.places.rows[PLACE]
    assert (place.deleted_at, place.version) == (DEFAULT_NOW, 2)
    assert [(m.place_id, m.version) for m in (world.memories.rows[MINE], world.memories.rows[THEIRS])] == [
        (None, 2),
        (None, 5),
    ]
    assert [(event.action, event.entity_id) for event in world.audit.events] == [
        ("memory.updated", MINE),
        ("memory.updated", THEIRS),
        ("place.deleted", PLACE.value),
    ]
    assert all(event.actor == AUTHOR for event in world.audit.events)
    assert world.audit.events[1].changes == {
        "place_id": {"from": str(PLACE), "to": None},
        "version": {"from": 4, "to": 5},
    }
    assert world.audit.events[2].changes["version"] == {"from": 1, "to": 2}
    # The place goes last.
    assert [(c.entity_type, c.entity_id, c.author_id) for c in world.changes.changes] == [
        ("memory", MINE, AUTHOR.user_id),
        ("memory", THEIRS, PARTNER.user_id),
        ("place", PLACE.value, AUTHOR.user_id),
    ]


@pytest.mark.req("REQ-F-SYNC-05")
def test_a_repeated_delete_has_no_effect() -> None:
    world = World()
    world.use_case.execute(AUTHOR, PLACE.value)
    world.use_case.execute(AUTHOR, PLACE.value)
    assert world.places.rows[PLACE].version == 2
    assert (len(world.changes.changes), len(world.audit.events), world.audit.rejected) == (3, 3, [])


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.parametrize(
    ("actor", "place_id", "error"),
    [(PARTNER, PLACE.value, NotAuthor), (STRANGER, PLACE.value, NotFound), (AUTHOR, uuid.uuid4(), NotFound)],
    ids=["partner", "another-couple", "not-a-uuid7"],
)
def test_a_rejected_delete_is_audited(actor: Actor, place_id: uuid.UUID, error: type[Exception]) -> None:
    world = World()
    with pytest.raises(error):
        world.use_case.execute(actor, place_id)
    [event] = world.audit.rejected
    assert (event.action, event.outcome, event.entity_id) == ("place.deleted", "rejected", place_id)
    assert (world.audit.events, world.changes.changes) == ([], [])
    assert world.memories.rows[MINE].place_id == PLACE
