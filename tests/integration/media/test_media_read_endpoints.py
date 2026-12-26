"""POST /api/v1/media/urls and GET /api/v1/media/{media_id} (IMPL-API-001 F4.7; ADR-007 §5, DEC-067)."""

from __future__ import annotations

import http.client
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media import wiring
from cherrylove.media.domain.asset import MediaAsset, RejectionCode
from cherrylove.media.domain.keys import Variant, asset_prefix, variant_key
from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user
from tests.integration.media.media_factories import new_asset

pytestmark = pytest.mark.integration

URLS = "/api/v1/media/urls"


def _couple() -> tuple[Couple, User, User]:
    owner, partner = (make_user(f"r.{uuid.uuid4().hex}@example.com") for _ in range(2))
    return make_couple(owner, partner), owner, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _stored(asset: MediaAsset) -> MediaAsset:
    assert DjangoMediaAssetRepository().add(asset)
    return asset


def _ready(couple: Couple, owner: User) -> MediaAsset:
    pending = new_asset(couple, owner)
    return _stored(pending.mark_ready(stored_bytes=100, variants=(Variant.THUMB_400,), now=CREATED_AT))


def _item(media_id: object, variant: str = "original") -> dict[str, str]:
    return {"media_id": str(media_id), "variant": variant}


def _sign(client: Client, user: User, body: object) -> Any:
    return client.post(URLS, body, content_type="application/json", headers=_bearer(user))


def _signed_ids(client: Client, user: User, *items: dict[str, str]) -> list[str]:
    response = _sign(client, user, {"items": list(items)})
    assert response.status_code == 200
    return [url["media_id"] for url in response.json()["urls"]]


def _get(client: Client, user: User, media_id: object) -> Any:
    return client.get(f"/api/v1/media/{media_id}", headers=_bearer(user))


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_the_queries_do_not_grow_with_the_number_of_ids(client: Client) -> None:
    couple, owner, _ = _couple()
    items = [_item(_ready(couple, owner).id) for _ in range(100)]
    _signed_ids(client, owner, items[0])  # whatever is cached on first use is cached now

    counts = []
    for batch in (items[:1], items):
        with CaptureQueriesContext(connection) as queries:
            assert len(_signed_ids(client, owner, *batch)) == len(batch)
        counts.append(len(queries))

    assert counts[0] == counts[1]


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
def test_another_couples_ids_are_left_out_like_unknown_ones(client: Client) -> None:
    couple, owner, _ = _couple()
    other, stranger, _ = _couple()
    mine, theirs = _ready(couple, owner), _ready(other, stranger)

    with_theirs = _sign(client, owner, {"items": [_item(theirs.id)]})
    with_unknown = _sign(client, owner, {"items": [_item(uuid.uuid7())]})

    assert with_theirs.status_code == with_unknown.status_code == 200
    assert with_theirs.json() == with_unknown.json() == {"urls": []}
    assert _signed_ids(client, owner, _item(theirs.id), _item(mine.id)) == [str(mine.id)]


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.django_db(transaction=True)
def test_only_ready_assets_and_their_variants_are_signed(client: Client) -> None:
    couple, owner, _ = _couple()
    pending = _stored(new_asset(couple, owner))
    rejected = _stored(new_asset(couple, owner).reject(RejectionCode.UNDECODABLE, now=CREATED_AT))
    deleted = _stored(new_asset(couple, owner).delete(now=CREATED_AT))
    ready = _ready(couple, owner)
    items = [_item(asset.id) for asset in (pending, rejected, deleted)]
    items += [_item(ready.id, variant) for variant in ("nonsense", "poster_800", "original", "thumb_400")]

    response = _sign(client, owner, {"items": items})

    assert response.status_code == 200
    assert [(url["media_id"], url["variant"]) for url in response.json()["urls"]] == [
        (str(ready.id), "original"),
        (str(ready.id), "thumb_400"),
    ]


@pytest.mark.req("REQ-N-PERF-02")
@pytest.mark.django_db(transaction=True)
def test_input_limits_and_no_session(client: Client) -> None:
    _, owner, _ = _couple()

    assert _sign(client, owner, {"items": [_item(uuid.uuid7()) for _ in range(100)]}).status_code == 200
    assert _sign(client, owner, {"items": []}).json() == {"urls": []}
    too_many = _sign(client, owner, {"items": [_item(uuid.uuid7()) for _ in range(101)]})
    assert too_many.status_code == 400
    assert too_many.json()["errors"] == [{"pointer": "/items", "code": "too_long"}]
    for body in ({}, {"items": "no"}, {"items": [_item("not-a-uuid")]}, {"items": [{"media_id": str(uuid.uuid7())}]}):
        assert _sign(client, owner, body).status_code == 400
    assert client.post(URLS, {"items": []}, content_type="application/json").status_code == 401
    assert client.get(f"/api/v1/media/{uuid.uuid7()}").status_code == 401


@pytest.mark.req("REQ-N-SEC-06")
@pytest.mark.django_db(transaction=True)
def test_the_signed_url_serves_the_bytes_from_the_public_host(client: Client, tmp_path: Path) -> None:
    couple, owner, _ = _couple()
    asset = _ready(couple, owner)
    source = tmp_path / "source"
    source.write_bytes(b"picture")
    storage = wiring.object_storage()
    key = variant_key(CoupleId(couple.id), asset.id, Variant.ORIGINAL)
    storage.upload(source, key, content_type="image/jpeg", cache_control="private")
    try:
        before = timezone.now()
        [signed] = _sign(client, owner, {"items": [_item(asset.id)]}).json()["urls"]
        after = timezone.now()

        expires_at = datetime.fromisoformat(signed["expires_at"])
        assert before + timedelta(minutes=10) <= expires_at <= after + timedelta(minutes=10)
        url = urlsplit(signed["url"])
        assert url.netloc == urlsplit(settings.S3_PUBLIC_ENDPOINT).netloc
        conn = http.client.HTTPConnection(url.netloc, timeout=10)
        conn.request("GET", f"{url.path}?{url.query}")
        response = conn.getresponse()
        assert (response.status, response.read()) == (200, b"picture")
        conn.close()
    finally:
        storage.delete_prefix(asset_prefix(CoupleId(couple.id), asset.id))


@pytest.mark.req("REQ-F-SYNC-10")
@pytest.mark.django_db(transaction=True)
def test_both_partners_see_every_status_and_another_couple_does_not(client: Client) -> None:
    couple, owner, partner = _couple()
    _, stranger, _ = _couple()
    cases: list[tuple[MediaAsset, str, list[str], str | None]] = [
        (_stored(new_asset(couple, owner)), "pending", [], None),
        (
            _stored(new_asset(couple, owner).reject(RejectionCode.TYPE_MISMATCH, now=CREATED_AT)),
            "rejected",
            [],
            "type_mismatch",
        ),
        (_ready(couple, owner), "ready", ["thumb_400"], None),
        (_stored(new_asset(couple, owner).delete(now=CREATED_AT)), "deleted", [], None),
    ]

    for asset, status, variants, code in cases:
        for user in (owner, partner):
            response = _get(client, user, asset.id)
            assert response.status_code == 200
            assert response.json() == {
                "id": str(asset.id),
                "kind": "photo",
                "status": status,
                "variants": variants,
                "rejection_code": code,
            }
        assert _get(client, stranger, asset.id).status_code == 404
    assert _get(client, owner, uuid.uuid7()).status_code == 404
