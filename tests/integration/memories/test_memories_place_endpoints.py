"""PUT, GET and DELETE /api/v1/places/{place_id} (REQ-F-PLACE-01/03/05, REQ-F-SYNC-03/05)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories.infrastructure.orm import Place as PlaceRow
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncEntityIndex, SyncState
from tests.integration.cards.factories import make_couple, make_user

pytestmark = pytest.mark.integration

VALID: dict[str, object] = {"name": "Parque del Perro", "latitude": 3.4372, "longitude": -76.5413}


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"p.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _url(place_id: uuid.UUID) -> str:
    return f"/api/v1/places/{place_id}"


def _put(client: Client, user: User, place_id: uuid.UUID, **changes: object) -> Any:
    return client.put(_url(place_id), {**VALID, **changes}, content_type="application/json", headers=_bearer(user))


def _get(client: Client, user: User, place_id: uuid.UUID) -> Any:
    return client.get(_url(place_id), headers=_bearer(user))


def _delete(client: Client, user: User, place_id: uuid.UUID) -> Any:
    return client.delete(_url(place_id), headers=_bearer(user))


def _audited(place_id: uuid.UUID) -> list[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT action, outcome FROM audit_event WHERE entity_id = %s ORDER BY id", [place_id])
        return [(action, outcome) for action, outcome in cursor.fetchall()]


def _audit_text(place_id: uuid.UUID) -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT changes::text FROM audit_event WHERE entity_id = %s", [place_id])
        return " ".join(changes for (changes,) in cursor.fetchall())


@pytest.mark.req("REQ-F-PLACE-01")
@pytest.mark.django_db(transaction=True)
def test_create_edit_view_and_delete(client: Client) -> None:
    couple, author, partner = _couple()
    place_id = uuid.uuid7()
    text = "  the bench by the tree \n"

    created = _put(client, author, place_id, description=text)
    assert created.status_code == 201
    body = created.json()
    assert (body["id"], body["author_id"], body["version"]) == (str(place_id), str(author.id), 1)
    assert (body["name"], body["latitude"], body["longitude"], body["description"]) == (
        VALID["name"],
        3.4372,
        -76.5413,
        text,
    )
    assert (body["memory_count"], body["memory_ids"]) == (0, [])
    stored = PlaceRow.objects.for_couple(CoupleId(couple.id)).get(id=place_id)
    assert stored.description_enc is not None
    assert text.strip().encode() not in bytes(stored.description_enc)
    assert SyncEntityIndex.objects.get(couple_id=couple.id, entity_id=place_id).entity_type == "place"

    same = _put(client, author, place_id, description=text, latitude=3.43720004, base_version=9)
    assert (same.status_code, same.json()["version"]) == (200, 1)
    assert _get(client, partner, place_id).json() == body

    edited = _put(client, author, place_id, name="Renamed place")
    assert (edited.status_code, edited.json()["version"], edited.json()["description"]) == (200, 2, None)
    assert _put(client, author, place_id, name="Renamed place", description="").json()["version"] == 2

    assert _delete(client, author, place_id).status_code == 204
    assert _delete(client, author, place_id).status_code == 204
    assert _get(client, author, place_id).status_code == 404
    gone = _put(client, author, place_id)
    assert (gone.status_code, gone.json()["code"]) == (410, "entity_deleted")
    assert _get(client, partner, place_id).status_code == 404
    assert _put(client, partner, place_id).status_code == 404
    assert _delete(client, partner, place_id).status_code == 404

    assert SyncState.objects.get(couple_id=couple.id).last_seq == 3
    assert _audited(place_id) == [
        ("place.created", "success"),
        ("place.viewed", "success"),
        ("place.updated", "success"),
        ("place.deleted", "success"),
        ("place.updated", "rejected"),
        # The partner cannot see the tombstone, so their write is a create of a taken ID.
        ("place.created", "rejected"),
        ("place.deleted", "rejected"),
    ]
    audit_text = _audit_text(place_id)
    for secret in (str(VALID["name"]), "Renamed place", "the bench", "3.4372"):
        assert secret not in audit_text


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_only_the_author_writes_and_other_couples_see_nothing(client: Client) -> None:
    _, author, partner = _couple()
    _, stranger, _ = _couple()
    place_id = uuid.uuid7()
    assert _put(client, author, place_id).status_code == 201

    assert _get(client, partner, place_id).status_code == 200
    for response in (_put(client, partner, place_id), _delete(client, partner, place_id)):
        assert (response.status_code, response.json()["code"]) == (403, "not_author")
    for response in (
        _get(client, stranger, place_id),
        _put(client, stranger, place_id),
        _delete(client, stranger, place_id),
        _get(client, author, uuid.uuid7()),
        _delete(client, author, uuid.uuid4()),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "not_found")


@pytest.mark.req("REQ-F-PLACE-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("changes", "pointer", "code"),
    [
        ({"name": "  "}, "/name", "too_short"),
        ({"name": ""}, "/name", "too_short"),
        ({"name": "a" * 121}, "/name", "too_long"),
        ({"description": "a" * 4001}, "/description", "too_long"),
        ({"latitude": "nan"}, "/latitude", "invalid_format"),
        ({"latitude": "inf"}, "/latitude", "invalid_format"),
        ({"longitude": "-inf"}, "/longitude", "invalid_format"),
        ({"latitude": "3.4"}, "/latitude", "invalid_format"),
        ({"longitude": True}, "/longitude", "invalid_format"),
        ({"latitude": -90.0000001}, "/latitude", "below_minimum"),
        ({"latitude": 90.0000001}, "/latitude", "above_maximum"),
        ({"longitude": -180.1}, "/longitude", "below_minimum"),
        ({"longitude": 180.1}, "/longitude", "above_maximum"),
    ],
)
def test_invalid_input(client: Client, changes: dict[str, object], pointer: str, code: str) -> None:
    _, author, _ = _couple()
    place_id = uuid.uuid7()
    response = _put(client, author, place_id, **changes)
    assert response.status_code == 400
    assert [(error["pointer"], error["code"]) for error in response.json()["errors"]] == [(pointer, code)]
    assert _audited(place_id) == []


@pytest.mark.req("REQ-F-PLACE-01")
@pytest.mark.django_db(transaction=True)
def test_a_bare_nan_token_is_rejected(client: Client) -> None:
    _, author, _ = _couple()
    raw = json.dumps({**VALID, "latitude": float("nan")})
    response = client.generic("PUT", _url(uuid.uuid7()), raw, content_type="application/json", headers=_bearer(author))
    assert response.status_code == 400
    # The strict JSON parser refuses the whole document, so the error points at its root.
    assert response.json()["errors"] == [{"pointer": "", "code": "invalid_format"}]


@pytest.mark.req("REQ-F-PLACE-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("latitude", "longitude"), [(90, 180), (-90, -180)])
def test_the_limits_are_accepted(client: Client, latitude: int, longitude: int) -> None:
    _, author, _ = _couple()
    response = _put(
        client,
        author,
        uuid.uuid7(),
        name="a" * 120,
        description="a" * 4000,
        latitude=latitude,
        longitude=longitude,
    )
    assert response.status_code == 201
    assert (response.json()["latitude"], response.json()["longitude"]) == (latitude, longitude)


@pytest.mark.req("REQ-F-SYNC-03")
@pytest.mark.django_db(transaction=True)
def test_an_id_that_is_not_a_uuid7_is_rejected(client: Client) -> None:
    _, author, _ = _couple()
    response = _put(client, author, uuid.uuid4())
    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/place_id", "code": "invalid_uuid_version"}]


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_every_method_needs_a_token(client: Client) -> None:
    url = _url(uuid.uuid7())
    assert client.get("/api/v1/places").status_code == 401
    assert client.get(url).status_code == 401
    assert client.put(url, {}, content_type="application/json").status_code == 401
    assert client.delete(url).status_code == 401
