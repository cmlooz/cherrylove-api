"""Deterministic draw of the past card (REQ-F-CARD-02, ADR-014 §4): a hash, never a random generator."""

from __future__ import annotations

import hashlib
from datetime import date

from cherrylove.shared.domain.ids import CoupleId


class Sha256CardDraw:
    def position(self, couple_id: CoupleId, day: date, pool_size: int) -> int:
        digest = hashlib.sha256(f"{couple_id.value}:{day.isoformat()}".encode()).digest()
        return int.from_bytes(digest) % pool_size
