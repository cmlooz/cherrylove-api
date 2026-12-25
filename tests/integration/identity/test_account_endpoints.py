"""Me, couple header and change password over HTTP (IMPL-API-001 F2.16, F4.13; REQ-F-ACC-01…04, REQ-F-HOME-01)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from cherrylove.identity.infrastructure.orm import Couple, CoupleMembership, User
from cherrylove.media.domain.asset import MediaAsset, MediaKind, MediaStatus, RejectionCode
from cherrylove.media.domain.keys import MediaId
from cherrylove.media.infrastructure.orm import MediaStorage as MediaStorageRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import CREATED_AT
from tests.integration.media.media_factories import new_asset

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"
SIZE = 100


def _user(couple: Couple, slot: int, name: str, **fields: Any) -> User:
    user = User.objects.create_user(f"m.{uuid.uuid4().hex[:8]}@example.com", PASSWORD, name=name, **fields)
    CoupleMembership.objects.create(couple=couple, user=user, slot=slot)
    return user


def _login(client: Client, user: User) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        {"email": user.email, "password": PASSWORD, "client": "mobile"},
        content_type="application/json",
    )
    pair: dict[str, str] = response.json()
    return pair


def _bearer(pair: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {pair['access']}"}


def _refresh(client: Client, pair: dict[str, str]) -> int:
    response = client.post("/api/v1/auth/refresh", {"refresh": pair["refresh"]}, content_type="application/json")
    return response.status_code


def _patch_me(client: Client, pair: dict[str, str], **body: object) -> Any:
    return client.patch("/api/v1/me", body, content_type="application/json", headers=_bearer(pair))


def _media_couple() -> Couple:
    """A couple that can hold and delete files."""
    couple = Couple.objects.create()
    provision_sync_state(CoupleId(couple.id))
    MediaStorageRow(couple_id=couple.id, used_bytes=10 * SIZE).save(force_insert=True)
    return couple


def _asset(couple: Couple, owner: User, *, kind: MediaKind = MediaKind.AVATAR, completed: bool = True) -> uuid.UUID:
    asset = replace(new_asset(couple, owner, size_bytes=SIZE), kind=kind)
    if completed:
        asset = replace(asset, status=MediaStatus.READY, stored_bytes=SIZE, ready_at=CREATED_AT)
    DjangoMediaAssetRepository().add(asset)
    return asset.id.value


def _stored(couple: Couple, media_id: uuid.UUID) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(CoupleId(couple.id), MediaId(media_id))
    assert found is not None
    return found


@pytest.mark.req("REQ-F-ACC-02")
@pytest.mark.django_db(transaction=True)
def test_me_shows_my_account_and_my_partner(client: Client) -> None:
    couple = Couple.objects.create()
    camila = _user(couple, 1, "Camila", birth_date=date(1996, 3, 9))
    alone = _login(client, camila)
    assert client.get("/api/v1/me", headers=_bearer(alone)).json()["partner"] is None
    andres = _user(couple, 2, "Andrés")
    me = client.get("/api/v1/me", headers=_bearer(alone)).json()
    assert me == {
        "id": str(camila.id),
        "email": camila.email,
        "name": "Camila",
        "birth_date": "1996-03-09",
        "language": "es",
        "avatar_media_id": None,
        "partner": {"id": str(andres.id), "name": "Andrés", "avatar_media_id": None},
    }
    assert "birth_date" not in client.get("/api/v1/me", headers=_bearer(_login(client, andres))).json()
    assert client.get("/api/v1/me").status_code == 401


@pytest.mark.req("REQ-F-ACC-04")
@pytest.mark.django_db(transaction=True)
def test_patch_me_edits_name_and_language_but_never_the_birth_date(client: Client) -> None:
    camila = _user(Couple.objects.create(), 1, "Camila", birth_date=date(1996, 3, 9))
    pair = _login(client, camila)
    response = client.patch(
        "/api/v1/me",
        {"name": "Cami", "language": "en", "birth_date": "2000-01-01"},
        content_type="application/json",
        headers=_bearer(pair),
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["language"], body["birth_date"]) == ("Cami", "en", "1996-03-09"), "DEC-025"
    avatar = client.patch(
        "/api/v1/me", {"avatar_media_id": str(uuid.uuid7())}, content_type="application/json", headers=_bearer(pair)
    )
    assert avatar.status_code == 400
    assert avatar.json()["errors"] == [{"pointer": "/avatar_media_id", "code": "invalid_media"}]


@pytest.mark.req("REQ-F-ACC-01")
@pytest.mark.django_db(transaction=True)
def test_patch_me_sets_replaces_and_removes_the_avatar(client: Client) -> None:
    couple = _media_couple()
    camila = _user(couple, 1, "Camila")
    pair = _login(client, camila)
    first, second = _asset(couple, camila), _asset(couple, camila)

    response = _patch_me(client, pair, avatar_media_id=str(first))
    assert (response.status_code, response.json()["avatar_media_id"]) == (200, str(first))
    assert _stored(couple, first).attached_at is not None

    response = _patch_me(client, pair, avatar_media_id=str(second))
    assert (response.status_code, response.json()["avatar_media_id"]) == (200, str(second))
    assert _stored(couple, first).status is MediaStatus.DELETED
    assert _stored(couple, second).attached_at is not None

    response = _patch_me(client, pair, avatar_media_id=None)
    assert (response.status_code, response.json()["avatar_media_id"]) == (200, None)
    assert _stored(couple, second).status is MediaStatus.DELETED


@pytest.mark.req("REQ-F-ACC-01")
@pytest.mark.django_db(transaction=True)
def test_replacing_the_avatar_takes_the_locks_in_the_shared_order(client: Client) -> None:
    couple = _media_couple()
    camila = _user(couple, 1, "Camila")
    pair = _login(client, camila)
    first, second = _asset(couple, camila), _asset(couple, camila)
    assert _patch_me(client, pair, avatar_media_id=str(first)).status_code == 200

    with CaptureQueriesContext(connection) as queries:
        assert _patch_me(client, pair, avatar_media_id=str(second)).status_code == 200

    tables = ("identity_user", "media_asset", "media_storage", "sync_state")
    locks = [query["sql"] for query in queries if "FOR UPDATE" in query["sql"] or "UPDATE sync_state" in query["sql"]]
    locked = [table for sql in locks for table in tables if table in sql]
    assert locked == ["identity_user", "media_asset", "media_asset", "media_storage", "sync_state"]


@pytest.mark.req("REQ-F-ACC-01")
@pytest.mark.parametrize(
    ("of_partner", "kind", "completed"),
    [(True, MediaKind.AVATAR, True), (False, MediaKind.PHOTO, True), (False, MediaKind.AVATAR, False)],
    ids=["partner's avatar", "my photo", "not completed"],
)
@pytest.mark.django_db(transaction=True)
def test_an_unusable_avatar_rolls_the_whole_update_back(
    client: Client, of_partner: bool, kind: MediaKind, completed: bool
) -> None:
    couple = _media_couple()
    camila, andres = _user(couple, 1, "Camila"), _user(couple, 2, "Andrés")
    pair = _login(client, camila)
    current = _asset(couple, camila)
    assert _patch_me(client, pair, avatar_media_id=str(current)).status_code == 200
    refused = _asset(couple, andres if of_partner else camila, kind=kind, completed=completed)

    response = _patch_me(client, pair, name="Cami", avatar_media_id=str(refused))

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/avatar_media_id", "code": "invalid_media"}]
    camila.refresh_from_db()
    assert (camila.name, camila.avatar_media_id) == ("Camila", current)
    assert _stored(couple, current).status is MediaStatus.READY
    assert _stored(couple, refused).attached_at is None


@pytest.mark.req("DEC-080", "ADR-007", "DEC-066")
@pytest.mark.django_db(transaction=True)
def test_an_own_rejected_avatar_is_still_a_400(client: Client) -> None:
    couple = _media_couple()
    camila = _user(couple, 1, "Camila")
    pair = _login(client, camila)
    rejected = replace(
        new_asset(couple, camila, size_bytes=SIZE),
        kind=MediaKind.AVATAR,
        status=MediaStatus.REJECTED,
        rejection_code=RejectionCode.UNDECODABLE,
    )
    DjangoMediaAssetRepository().add(rejected)

    response = _patch_me(client, pair, avatar_media_id=str(rejected.id.value))

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/avatar_media_id", "code": "invalid_media"}]
    camila.refresh_from_db()
    assert camila.avatar_media_id is None


@pytest.mark.req("REQ-F-ACC-03")
@pytest.mark.django_db(transaction=True)
def test_changing_the_password_keeps_this_device_and_signs_out_the_others(client: Client) -> None:
    camila = _user(Couple.objects.create(), 1, "Camila")
    this_device, other_device = _login(client, camila), _login(client, camila)
    wrong = client.post(
        "/api/v1/me/password",
        {"current_password": "not it", "new_password": "a new long passphrase"},
        content_type="application/json",
        headers=_bearer(this_device),
    )
    assert wrong.status_code == 400
    assert wrong.json()["errors"] == [{"pointer": "/current_password", "code": "incorrect_password"}]

    changed = client.post(
        "/api/v1/me/password",
        {"current_password": PASSWORD, "new_password": "a new long passphrase"},
        content_type="application/json",
        headers=_bearer(this_device),
    )
    assert changed.status_code == 204
    assert _refresh(client, other_device) == 401
    assert _refresh(client, this_device) == 200, "the current session survives (DEC-051)"
    camila.refresh_from_db()
    assert camila.check_password("a new long passphrase")


@pytest.mark.req("REQ-F-HOME-01")
@pytest.mark.django_db(transaction=True)
def test_the_couple_header_lists_both_partners_in_slot_order(client: Client) -> None:
    couple = Couple.objects.create(relationship_start=date(2023, 2, 14))
    camila, andres = _user(couple, 1, "Camila"), _user(couple, 2, "Andrés")
    header = client.get("/api/v1/couple", headers=_bearer(_login(client, andres))).json()
    assert [partner["id"] for partner in header["partners"]] == [str(camila.id), str(andres.id)]
    assert (header["id"], header["relationship_start"], header["timezone"]) == (
        str(couple.id),
        "2023-02-14",
        "America/Bogota",
    )
    assert isinstance(header["days_together"], int)
    assert header["days_together"] > 1000
