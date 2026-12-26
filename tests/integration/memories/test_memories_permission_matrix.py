"""Memory, song and place rows of the permission matrix (IMPL-API-001 F4.14; ADR-005 §7). Both partners read;
only the author edits and deletes (403 for the partner); another couple gets 404 and anonymous 401. A tombstone
is unknown to the partner (404), while its author gets 410 on edit and 204 on a repeated delete (DEC-057).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from django.test import Client

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.memories.infrastructure.orm import Song as SongRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.cross_couple import FACTORIES, api_routes
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_place_row, make_song_row

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class _Resource:
    name: str
    collection: str
    make: Callable[..., Any]
    rows: Callable[[CoupleId], Any]
    # Differs from what `make` stores, so an accepted edit is a real write.
    body: dict[str, object]


RESOURCES = [
    _Resource(
        name="memory",
        collection="/api/v1/memories",
        make=make_memory_row,
        rows=MemoryRow.objects.for_couple,
        body={"memory_date": "2026-11-01", "media_kind": "photo", "external_url": "https://example.com/other.jpg"},
    ),
    _Resource(
        name="song",
        collection="/api/v1/songs",
        make=make_song_row,
        rows=SongRow.objects.for_couple,
        body={"title": "Another song", "source": {"type": "youtube", "provider_ref": "dQw4w9WgXcQ"}},
    ),
    _Resource(
        name="place",
        collection="/api/v1/places",
        make=make_place_row,
        rows=PlaceRow.objects.for_couple,
        body={"name": "Another place", "latitude": 1.5, "longitude": 2.5},
    ),
]

every_resource = pytest.mark.parametrize("resource", RESOURCES, ids=[resource.name for resource in RESOURCES])


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"pm.{uuid.uuid4().hex}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User | None) -> dict[str, str]:
    """No user is anonymous."""
    return {} if user is None else {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _list(client: Client, user: User | None, resource: _Resource) -> Any:
    return client.get(resource.collection, headers=_bearer(user))


def _get(client: Client, user: User | None, resource: _Resource, item_id: uuid.UUID) -> Any:
    return client.get(f"{resource.collection}/{item_id}", headers=_bearer(user))


def _put(client: Client, user: User | None, resource: _Resource, item_id: uuid.UUID) -> Any:
    url = f"{resource.collection}/{item_id}"
    return client.put(url, resource.body, content_type="application/json", headers=_bearer(user))


def _delete(client: Client, user: User | None, resource: _Resource, item_id: uuid.UUID) -> Any:
    return client.delete(f"{resource.collection}/{item_id}", headers=_bearer(user))


def _listed(client: Client, user: User, resource: _Resource) -> list[str]:
    response = _list(client, user, resource)
    assert response.status_code == 200
    return [item["id"] for item in response.json()["results"]]


def _stored(resource: _Resource, couple: Couple, item_id: uuid.UUID) -> dict[str, Any]:
    row: dict[str, Any] = resource.rows(CoupleId(couple.id)).filter(id=item_id).values().get()
    return row


def _exists(resource: _Resource, couple: Couple, item_id: uuid.UUID) -> bool:
    return bool(resource.rows(CoupleId(couple.id)).filter(id=item_id).exists())


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_list_and_get_both_partners_allowed(client: Client, resource: _Resource) -> None:
    couple, author, partner = _couple()
    item_id = resource.make(couple, author).id

    for user in (author, partner):
        assert _listed(client, user, resource) == [str(item_id)]
        assert _get(client, user, resource, item_id).status_code == 200


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_list_and_get_other_couple_sees_nothing(client: Client, resource: _Resource) -> None:
    couple, author, _ = _couple()
    _, stranger, _ = _couple()
    item_id = resource.make(couple, author).id

    assert _listed(client, stranger, resource) == []
    assert _refusal(_get(client, stranger, resource, item_id)) == (404, "not_found")


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_create_every_partner_allowed_in_their_own_couple(client: Client, resource: _Resource) -> None:
    couple, author, partner = _couple()
    other, stranger, _ = _couple()

    for user, home in ((author, couple), (partner, couple), (stranger, other)):
        item_id = uuid.uuid7()
        assert _put(client, user, resource, item_id).status_code == 201
        assert _stored(resource, home, item_id)["author_id"] == user.id


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_edit_and_delete_author_allowed(client: Client, resource: _Resource) -> None:
    couple, author, _ = _couple()
    item_id = resource.make(couple, author).id

    edited = _put(client, author, resource, item_id)
    assert (edited.status_code, edited.json()["version"]) == (200, 2)
    assert _delete(client, author, resource, item_id).status_code == 204
    assert _stored(resource, couple, item_id)["deleted_at"] is not None


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_edit_and_delete_partner_forbidden(client: Client, resource: _Resource) -> None:
    couple, author, partner = _couple()
    item_id = resource.make(couple, author).id
    before = _stored(resource, couple, item_id)

    assert _refusal(_put(client, partner, resource, item_id)) == (403, "not_author")
    assert _refusal(_delete(client, partner, resource, item_id)) == (403, "not_author")
    assert _stored(resource, couple, item_id) == before


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_edit_and_delete_other_couple_not_found(client: Client, resource: _Resource) -> None:
    couple, author, _ = _couple()
    other, stranger, _ = _couple()
    item_id = resource.make(couple, author).id
    before = _stored(resource, couple, item_id)

    assert _refusal(_put(client, stranger, resource, item_id)) == (404, "not_found")
    assert _refusal(_delete(client, stranger, resource, item_id)) == (404, "not_found")
    assert _stored(resource, couple, item_id) == before
    assert not _exists(resource, other, item_id)


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_every_operation_anonymous_denied(client: Client, resource: _Resource) -> None:
    couple, author, _ = _couple()
    item_id = resource.make(couple, author).id
    before = _stored(resource, couple, item_id)
    new_id = uuid.uuid7()

    assert _list(client, None, resource).status_code == 401
    assert _get(client, None, resource, item_id).status_code == 401
    assert _put(client, None, resource, new_id).status_code == 401
    assert _put(client, None, resource, item_id).status_code == 401
    assert _delete(client, None, resource, item_id).status_code == 401
    assert _stored(resource, couple, item_id) == before
    assert not _exists(resource, couple, new_id)


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_deleted_item_author(client: Client, resource: _Resource) -> None:
    couple, author, _ = _couple()
    item_id = resource.make(couple, author, deleted_at=CREATED_AT).id
    before = _stored(resource, couple, item_id)

    assert _listed(client, author, resource) == []
    assert _refusal(_get(client, author, resource, item_id)) == (404, "not_found")
    assert _refusal(_put(client, author, resource, item_id)) == (410, "entity_deleted")
    assert _delete(client, author, resource, item_id).status_code == 204
    assert _stored(resource, couple, item_id) == before


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@every_resource
def test_row_deleted_item_partner_not_found(client: Client, resource: _Resource) -> None:
    couple, author, partner = _couple()
    item_id = resource.make(couple, author, deleted_at=CREATED_AT).id
    before = _stored(resource, couple, item_id)

    assert _listed(client, partner, resource) == []
    # The partner cannot see the tombstone, so their PUT is a create of a taken ID.
    for response in (
        _get(client, partner, resource, item_id),
        _put(client, partner, resource, item_id),
        _delete(client, partner, resource, item_id),
    ):
        assert _refusal(response) == (404, "not_found")
    assert _stored(resource, couple, item_id) == before


@pytest.mark.req("REQ-N-SEC-02")
def test_row_cross_couple_harness_accounts_for_every_memories_route() -> None:
    routes = {route.name: route for route in api_routes() if route.name.startswith("memories_")}
    with_id = {f"memories_{resource.name}": f"{resource.name}_id" for resource in RESOURCES}
    # The lists take no ID: what another couple sees in them is checked above.
    no_path_id = {"memories_memories", "memories_songs", "memories_places"}

    assert set(routes) == set(with_id) | no_path_id
    for name, parameter in with_id.items():
        assert routes[name].parameters == (parameter,)
        assert set(FACTORIES[name].methods) == {"GET", "PUT", "DELETE"}
    for name in no_path_id:
        assert routes[name].parameters == (), f"{name} takes an ID in the path now, so it needs a factory"
