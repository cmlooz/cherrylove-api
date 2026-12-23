"""GET /api/v1/cards/today (IMPL-API-001 F3.5; REQ-F-CARD-01..04, ADR-011 §1, DEC-054/056)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from django.conf import settings
from django.db import connection
from django.test import Client

from cherrylove.cards import wiring
from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.redis_cache import RedisCache, redis_client
from cherrylove.sync.application.public import provision_sync_state
from tests.integration.cards.factories import make_card, make_couple, make_user

pytestmark = pytest.mark.integration

URL = "/api/v1/cards/today"
LONG_AGO = datetime(2020, 1, 1, 12, tzinfo=UTC)
# The application's 0.25 s timeout is for failing open; the test's own reads must not flake on it.
REDIS = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=5, socket_connect_timeout=5)


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"t.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _get(client: Client, user: User) -> Any:
    return client.get(URL, headers=_bearer(user))


def _keys(couple: Couple) -> list[bytes]:
    return list(REDIS.scan_iter(f"cl:cards:today:{couple.id}:*"))


def _views(card_id: uuid.UUID) -> list[uuid.UUID]:
    """The actors of the card's `card.viewed` events."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT actor_id FROM audit_event WHERE entity_id = %s AND action = 'card.viewed' ORDER BY id", [card_id]
        )
        return [actor_id for (actor_id,) in cursor.fetchall()]


@pytest.mark.req("REQ-F-CARD-02")
@pytest.mark.django_db(transaction=True)
def test_a_past_card_until_a_new_one_is_published_and_the_cache_holds_no_text(client: Client) -> None:
    couple, author, partner = _couple()
    past = make_card(couple, author, body="old secret", publish_at=LONG_AGO, published_at=LONG_AGO)

    first = _get(client, partner)
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "no-store"
    assert first.json()["mode"] == "random_past"
    assert [(card["id"], card["body"]) for card in first.json()["cards"]] == [(str(past.id), "old secret")]
    assert _get(client, author).json() == first.json()

    (key,) = _keys(couple)
    entry = REDIS.get(key)
    assert entry is not None
    assert b"random_past" in entry
    assert str(past.id).encode() in entry
    assert b"old secret" not in entry
    assert 0 < REDIS.ttl(key) <= timedelta(hours=24).total_seconds()

    new_id = uuid.uuid7()
    created = client.put(
        f"/api/v1/cards/{new_id}",
        {"body": "new secret", "publish_at": "2020-01-01T12:00:00Z"},
        content_type="application/json",
        headers=_bearer(author),
    )
    assert created.status_code == 201
    after = _get(client, partner).json()
    assert (after["mode"], [card["id"] for card in after["cards"]]) == ("today", [str(new_id)])
    assert len(_keys(couple)) == 2


@pytest.mark.req("REQ-N-PERF-04")
@pytest.mark.django_db(transaction=True)
def test_redis_down_gives_the_same_answer(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    couple, author, partner = _couple()
    make_card(couple, author, publish_at=LONG_AGO, published_at=LONG_AGO)
    expected = _get(client, partner).json()

    dead = RedisCache(redis_client("redis://127.0.0.1:1/0"))
    monkeypatch.setattr(wiring, "_cache", lambda: dead)
    response = _get(client, partner)
    assert (response.status_code, response.json()) == (200, expected)


@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.django_db(transaction=True)
def test_one_view_event_per_card_shown_and_the_scheduled_card_stays_hidden(client: Client) -> None:
    couple, author, partner = _couple()
    now = datetime.now(UTC)
    shown = make_card(couple, author, publish_at=now, published_at=now)
    scheduled = make_card(couple, author)

    body = _get(client, partner).json()

    assert (body["mode"], [card["id"] for card in body["cards"]]) == ("today", [str(shown.id)])
    assert _views(shown.id.value) == [partner.id]
    assert _views(scheduled.id.value) == []


@pytest.mark.req("REQ-F-CARD-02")
@pytest.mark.django_db(transaction=True)
def test_no_published_card_gives_an_empty_list_and_records_no_view(client: Client) -> None:
    couple, author, partner = _couple()
    scheduled = make_card(couple, author)

    response = _get(client, partner)

    assert (response.status_code, response.json()) == (200, {"mode": "random_past", "cards": []})
    assert _views(scheduled.id.value) == []


@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db
def test_an_anonymous_request_is_not_authenticated(client: Client) -> None:
    assert client.get(URL).status_code == 401
