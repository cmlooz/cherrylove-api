"""Identity facade for other modules (ADR-001 §3): the only door into `identity`.

The identity app registers its adapters at startup (`IdentityConfig.ready`), so callers never import identity
infrastructure and this layer never imports it either.
"""

from __future__ import annotations

from typing import Protocol
from zoneinfo import ZoneInfo

from cherrylove.shared.domain.ids import CoupleId


class CoupleTimezoneReader(Protocol):
    def timezone(self, couple_id: CoupleId) -> ZoneInfo: ...


_timezone_reader: CoupleTimezoneReader | None = None


def register_couple_timezone_reader(reader: CoupleTimezoneReader) -> None:
    global _timezone_reader  # noqa: PLW0603 - composition-root hook, set once at startup
    _timezone_reader = reader


def couple_timezone(couple_id: CoupleId) -> ZoneInfo:
    """The couple's IANA zone, which decides what "today" is (REQ-F-CARD-04)."""
    if _timezone_reader is None:
        raise RuntimeError("the identity app is not ready: no CoupleTimezoneReader registered")
    return _timezone_reader.timezone(couple_id)
