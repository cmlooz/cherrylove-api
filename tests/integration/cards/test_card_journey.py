"""F3 phase journey (IMPL-API-001 §7, F3; REQ-F-CARD-01/05/06/07, REQ-F-LOG-01, REQ-N-SEC-01).

A schedules a card → B only sees it counted → the clock passes publish_at → publish_due_cards → B reads it
today → A can no longer edit it → an audit row for the create, the publish and the view.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client

from cherrylove.cards import wiring
from cherrylove.cards.infrastructure.orm import Card as CardRow
from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.fakes.clock import FixedClock, SequentialIdGenerator
from tests.integration.cards.factories import make_couple, make_user

pytestmark = pytest.mark.integration

# Midday UTC, so "tomorrow" is also the next civil day in the couple's default timezone.
START = datetime(2026, 12, 10, 12, tzinfo=UTC)
TEXT = "see you tomorrow"


@pytest.fixture
def clock() -> Iterator[FixedClock]:
    """The clock of the cards wiring. Its cached cipher keeps the clock it was built with, so it is cleared too."""
    fixed = FixedClock(START)
    wiring._cipher.cache_clear()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("cherrylove.cards.wiring.SystemClock", lambda: fixed)
        yield fixed
    wiring._cipher.cache_clear()


def _couple() -> tuple[Couple, User, User]:
    author, partner = (make_user(f"j.{uuid.uuid4().hex[:8]}@example.com") for _ in range(2))
    couple = make_couple(author, partner)
    provision_sync_state(CoupleId(couple.id))
    return couple, author, partner


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _get(client: Client, user: User, url: str) -> Any:
    return client.get(url, headers=_bearer(user))


def _put(client: Client, user: User, card_id: uuid.UUID, body: str, publish_at: datetime) -> Any:
    return client.put(
        f"/api/v1/cards/{card_id}",
        {"body": body, "publish_at": publish_at.isoformat()},
        content_type="application/json",
        headers=_bearer(user),
    )


def _stored(couple: Couple, card_id: uuid.UUID) -> dict[str, Any]:
    """Read from the table, so that looking at the card records no view."""
    row = CardRow.objects.for_couple(CoupleId(couple.id)).filter(id=card_id)
    return dict(row.values("body_enc", "publish_at", "published_at", "version", "updated_at").get())


def _audited(card_id: uuid.UUID) -> list[tuple[str, str, uuid.UUID | None, uuid.UUID]]:
    """The successful events of the card. Sorted by action: two events of one instant have no order by ID."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT action, actor_type, actor_id, couple_id FROM audit_event "
            "WHERE entity_id = %s AND outcome = 'success' ORDER BY action",
            [card_id],
        )
        return [(row[0], row[1], row[2], row[3]) for row in cursor.fetchall()]


@pytest.mark.req("REQ-F-CARD-06")
@pytest.mark.req("REQ-F-CARD-01")
@pytest.mark.req("REQ-F-CARD-05")
@pytest.mark.req("REQ-F-CARD-07")
@pytest.mark.req("REQ-F-LOG-01")
@pytest.mark.req("REQ-N-SEC-01")
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("empty_card_table")
def test_a_scheduled_card_stays_hidden_until_published_and_is_then_read_only(client: Client, clock: FixedClock) -> None:
    couple, author, partner = _couple()
    card_id = SequentialIdGenerator(clock).new()
    publish_at = clock.now() + timedelta(days=1)

    created = _put(client, author, card_id, TEXT, publish_at)
    assert created.status_code == 201
    assert created.json()["published_at"] is None

    assert _get(client, partner, "/api/v1/cards/pending-count").json() == {"count": 1}
    assert _get(client, partner, f"/api/v1/cards/{card_id}").status_code == 404

    clock.advance(timedelta(days=1, minutes=1))
    out = StringIO()
    call_command("publish_due_cards", stdout=out)
    assert out.getvalue() == "published: 1\n"

    assert _get(client, partner, "/api/v1/cards/pending-count").json() == {"count": 0}
    today = _get(client, partner, "/api/v1/cards/today")
    assert today.status_code == 200
    assert today.json()["mode"] == "today"
    assert [(card["id"], card["body"]) for card in today.json()["cards"]] == [(str(card_id), TEXT)]

    published = _stored(couple, card_id)
    edit = _put(client, author, card_id, "changed", publish_at)
    assert (edit.status_code, edit.json()["code"]) == (409, "card_already_published")
    assert _stored(couple, card_id) == published

    assert _audited(card_id) == [
        ("card.created", "partner", author.id, couple.id),
        ("card.published", "system", None, couple.id),
        ("card.viewed", "partner", partner.id, couple.id),
    ]
