"""Couple storage quota (IMPL-API-001 F4.3; REQ-F-MEM-10, REQ-F-ADM-05, DEC-020, ADR-007 §4)."""

from __future__ import annotations

import pytest

from cherrylove.media.domain.errors import QuotaExceeded
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.ids import CoupleId
from tests.fakes.clock import DEFAULT_NOW, uuid7_at

COUPLE = CoupleId(uuid7_at(DEFAULT_NOW, 1))


def quota(used: int = 0, reserved: int = 0, limit: int = 100) -> StorageQuota:
    return StorageQuota(couple_id=COUPLE, used_bytes=used, reserved_bytes=reserved, limit_bytes=limit)


@pytest.mark.req("REQ-F-MEM-10")
def test_a_reservation_may_reach_the_limit_exactly() -> None:
    assert quota(used=40, reserved=30).reserve(30) == quota(used=40, reserved=60)


@pytest.mark.req("REQ-F-MEM-10")
def test_one_byte_over_the_limit_is_refused() -> None:
    with pytest.raises(QuotaExceeded) as error:
        quota(used=40, reserved=30).reserve(31)
    assert (error.value.code, error.value.status) == ("quota_exceeded", 409)
    assert error.value.params == {"limit_bytes": 100}


@pytest.mark.req("REQ-F-MEM-10")
def test_release_gives_the_reservation_back() -> None:
    assert quota(used=10, reserved=30).release(30) == quota(used=10)


@pytest.mark.req("REQ-F-MEM-10")
def test_settle_turns_the_declared_size_into_the_stored_bytes() -> None:
    assert quota(used=10, reserved=50).settle(declared_size=30, stored_bytes=45) == quota(used=55, reserved=20)


@pytest.mark.req("REQ-F-MEM-10")
def test_free_lowers_the_used_bytes() -> None:
    assert quota(used=55, reserved=20).free(45) == quota(used=10, reserved=20)
