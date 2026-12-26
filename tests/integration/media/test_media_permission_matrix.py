"""Media rows of the permission matrix (IMPL-API-001 step 14; ADR-005 §7, REQ-N-SEC-01), one test per row.
Invitees and staff are denied everything; both partners read every status but only get URLs of ready files;
only the owner completes an upload or uses the file as avatar.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from django.test import Client
from django_tasks_db.models import DBTaskResult

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaAsset, MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant
from cherrylove.media.infrastructure.orm import MediaAsset as MediaAssetRow
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.cross_couple import FACTORIES, api_routes
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.media.media_factories import new_asset

pytestmark = pytest.mark.integration

UPLOADS = "/api/v1/media/uploads"
URLS = "/api/v1/media/urls"
ME = "/api/v1/me"
READ_STATES = ["pending", "ready", "rejected", "deleted"]

# Media routes without an ID in the path: the cross-couple harness cannot address another couple's resource there.
NO_PATH_ID = {
    "media_create_upload": "the ID travels in the body; a used one gets the uniform 400 (upload endpoint tests)",
    "media_create_signed_urls": "the IDs travel in the body; another couple's are left out (read endpoint tests)",
}


def _couple() -> tuple[Couple, User, User]:
    owner, partner = (make_user(f"mm.{uuid.uuid4().hex}@example.com") for _ in range(2))
    couple = make_couple(owner, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, owner, partner


def _staff() -> User:
    staff = make_user(f"ms.{uuid.uuid4().hex}@example.com")
    User.objects.filter(id=staff.id).update(is_staff=True)
    return staff


def _asset(couple: Couple, owner: User, state: str, *, kind: MediaKind = MediaKind.PHOTO) -> MediaAsset:
    """Store an asset of `owner` in `state`; `completed` is a pending one already sent to validation."""
    asset = replace(new_asset(couple, owner), kind=kind)
    match state:
        case "completed":
            asset = asset.complete(now=CREATED_AT)
        case "ready":
            variant = Variant.AVATAR_256 if kind is MediaKind.AVATAR else Variant.THUMB_400
            asset = asset.mark_ready(stored_bytes=100, variants=(variant,), now=CREATED_AT)
        case "rejected":
            asset = asset.reject(RejectionCode.UNDECODABLE, now=CREATED_AT)
        case "deleted":
            asset = asset.delete(now=CREATED_AT)
    assert DjangoMediaAssetRepository().add(asset)
    return asset


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _headers(user: User | None) -> dict[str, str]:
    """No user is the invitee: no session."""
    return {} if user is None else _bearer(user)


def _create(client: Client, user: User | None, media_id: uuid.UUID) -> Any:
    body = {"media_id": str(media_id), "kind": "photo", "content_type": "image/jpeg", "size_bytes": 100}
    return client.post(UPLOADS, body, content_type="application/json", headers=_headers(user))


def _complete(client: Client, user: User | None, media_id: object) -> Any:
    return client.post(f"{UPLOADS}/{media_id}/complete", headers=_headers(user))


def _get(client: Client, user: User | None, media_id: object) -> Any:
    return client.get(f"/api/v1/media/{media_id}", headers=_headers(user))


def _sign(client: Client, user: User | None, media_id: object) -> Any:
    body = {"items": [{"media_id": str(media_id), "variant": "original"}]}
    return client.post(URLS, body, content_type="application/json", headers=_headers(user))


def _set_avatar(client: Client, user: User, media_id: object) -> Any:
    return client.patch(ME, {"avatar_media_id": str(media_id)}, content_type="application/json", headers=_bearer(user))


def _stored(asset: MediaAsset) -> MediaAsset:
    found = DjangoMediaAssetRepository().get(asset.couple_id, asset.id)
    assert found is not None
    return found


def _jobs(asset: MediaAsset) -> int:
    return DBTaskResult.objects.filter(args_kwargs__args__2=f"media.validate:{asset.id}").count()


def _exists(couple: Couple, media_id: uuid.UUID) -> bool:
    return MediaAssetRow.objects.for_couple(CoupleId(couple.id)).filter(id=media_id).exists()


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_create_upload_invitee_denied(client: Client) -> None:
    couple, _, _ = _couple()
    media_id = uuid.uuid7()
    assert _create(client, None, media_id).status_code == 401
    assert not _exists(couple, media_id)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_create_upload_partner_allowed(client: Client) -> None:
    couple, owner, partner = _couple()
    for user in (owner, partner):
        media_id = uuid.uuid7()
        assert _create(client, user, media_id).status_code == 201
        assert _exists(couple, media_id)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_create_upload_staff_denied(client: Client) -> None:
    couple, _, _ = _couple()
    media_id = uuid.uuid7()
    assert _create(client, _staff(), media_id).status_code == 401
    assert not _exists(couple, media_id)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_complete_invitee_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "pending")
    assert _complete(client, None, asset.id).status_code == 401
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_complete_owner_accepted(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "pending")

    response = _complete(client, owner, asset.id)

    assert (response.status_code, response.json()["status"]) == (202, "pending")
    assert _stored(asset).completed_at is not None
    assert _jobs(asset) == 1


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("state", "status"), [("completed", "pending"), ("ready", "ready")])
def test_row_complete_owner_repeated_has_no_effect(client: Client, state: str, status: str) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, state)

    response = _complete(client, owner, asset.id)

    assert (response.status_code, response.json()["status"]) == (202, status)
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_complete_owner_rejected_conflict(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "rejected")

    response = _complete(client, owner, asset.id)

    assert (response.status_code, response.json()["code"]) == (409, "media_rejected")
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_complete_owner_deleted_not_found(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "deleted")
    assert _complete(client, owner, asset.id).status_code == 404
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["pending", "completed", "ready", "rejected", "deleted"])
def test_row_complete_partner_not_found(client: Client, state: str) -> None:
    couple, owner, partner = _couple()
    asset = _asset(couple, owner, state)
    assert _complete(client, partner, asset.id).status_code == 404
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_complete_staff_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "pending")
    assert _complete(client, _staff(), asset.id).status_code == 401
    assert (_stored(asset), _jobs(asset)) == (asset, 0)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_get_asset_invitee_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    assert _get(client, None, _asset(couple, owner, "ready").id).status_code == 401


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", READ_STATES)
def test_row_get_asset_owner_allowed(client: Client, state: str) -> None:
    couple, owner, _ = _couple()
    response = _get(client, owner, _asset(couple, owner, state).id)
    assert (response.status_code, response.json()["status"]) == (200, state)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", READ_STATES)
def test_row_get_asset_partner_allowed(client: Client, state: str) -> None:
    couple, owner, partner = _couple()
    response = _get(client, partner, _asset(couple, owner, state).id)
    assert (response.status_code, response.json()["status"]) == (200, state)


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_get_asset_staff_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    assert _get(client, _staff(), _asset(couple, owner, "ready").id).status_code == 401


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_signed_urls_invitee_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    assert _sign(client, None, _asset(couple, owner, "ready").id).status_code == 401


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", READ_STATES)
def test_row_signed_urls_owner_allowed_only_when_ready(client: Client, state: str) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, state)

    response = _sign(client, owner, asset.id)

    assert response.status_code == 200
    signed = [url["media_id"] for url in response.json()["urls"]]
    assert signed == ([str(asset.id)] if state == "ready" else [])


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", READ_STATES)
def test_row_signed_urls_partner_allowed_only_when_ready(client: Client, state: str) -> None:
    couple, owner, partner = _couple()
    asset = _asset(couple, owner, state)

    response = _sign(client, partner, asset.id)

    assert response.status_code == 200
    signed = [url["media_id"] for url in response.json()["urls"]]
    assert signed == ([str(asset.id)] if state == "ready" else [])


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_signed_urls_staff_denied(client: Client) -> None:
    couple, owner, _ = _couple()
    assert _sign(client, _staff(), _asset(couple, owner, "ready").id).status_code == 401


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_attach_avatar_owner_allowed(client: Client) -> None:
    couple, owner, _ = _couple()
    asset = _asset(couple, owner, "ready", kind=MediaKind.AVATAR)

    response = _set_avatar(client, owner, asset.id)

    assert (response.status_code, response.json()["avatar_media_id"]) == (200, str(asset.id))
    assert _stored(asset).attached_at is not None


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
def test_row_attach_avatar_partner_invalid(client: Client) -> None:
    couple, owner, partner = _couple()
    asset = _asset(couple, owner, "ready", kind=MediaKind.AVATAR)

    response = _set_avatar(client, partner, asset.id)

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/avatar_media_id", "code": "invalid_media"}]
    assert _stored(asset) == asset


@pytest.mark.req("REQ-N-SEC-01")
def test_row_cross_couple_harness_accounts_for_every_media_route() -> None:
    routes = {route.name: route for route in api_routes() if route.name.startswith("media_")}
    with_id = {"media_complete_upload": ("POST",), "media_get_asset": ("GET",)}

    assert set(routes) == set(with_id) | set(NO_PATH_ID)
    for name, methods in with_id.items():
        assert routes[name].parameters == ("media_id",)
        assert FACTORIES[name].methods == methods
    for name in NO_PATH_ID:
        assert routes[name].parameters == (), f"{name} takes an ID in the path now, so it needs a factory"
