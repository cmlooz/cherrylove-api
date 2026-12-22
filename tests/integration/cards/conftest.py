"""Fixtures for card tests that look at the whole table."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from cherrylove.cards.infrastructure.orm import Card as CardRow


@pytest.fixture
def empty_card_table(transactional_db: None) -> Iterator[None]:
    """The publish job reads the cards of every couple, so rows of other tests would change its result.

    Transaction tests leave their rows behind: the router allows migrations on `maintenance` only, so Django's
    flush finds no tables on the app connection.
    """
    CardRow.unscoped.all().delete()
    yield
    CardRow.unscoped.all().delete()
