"""Couple B's token on couple A's resources → 404, for every registered route (IMPL-API-001 F2.17; ADR-005 §7).

The parameter list comes from `tests/cross_couple.py`; the architecture test makes sure every route with a
path parameter is there.
"""

from __future__ import annotations

import json
import uuid

import pytest
from django.test import Client
from django.urls import reverse

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.sync.application.public import provision_sync_state
from tests.cross_couple import FACTORIES, ResourceFactory
from tests.integration.cards.factories import make_couple, make_user

pytestmark = pytest.mark.integration


def _partner() -> tuple[Couple, User]:
    # A complete couple (data key, sync_state), so the intruder's write can get as far as a real one.
    user = make_user(f"x.{uuid.uuid4().hex[:8]}@example.com")
    couple = make_couple(user)
    provision_sync_state(CoupleId(couple.id))
    return couple, user


@pytest.mark.req("REQ-N-SEC-02")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("route", "factory"), sorted(FACTORIES.items()), ids=sorted(FACTORIES))
def test_another_couples_resource_does_not_exist_for_me(client: Client, route: str, factory: ResourceFactory) -> None:
    couple_a, author = _partner()
    url = reverse(route, kwargs=factory.create(couple_a, author))
    _, intruder = _partner()
    bearer = {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(intruder.id)).access}"}
    for method in factory.methods:
        body = json.dumps(factory.bodies.get(method, {}))
        response = client.generic(method, url, body, content_type="application/json", headers=bearer)
        assert (response.status_code, response.json()["code"]) == (404, "not_found"), method
