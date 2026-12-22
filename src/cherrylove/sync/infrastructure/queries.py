"""Read side of sync_state (ADR-006 §1, ADR-011 §1): the couple's seq, which versions cache keys."""

from __future__ import annotations

from cherrylove.shared.domain.ids import CoupleId
from cherrylove.sync.infrastructure.change_recorder import MissingSyncStateError
from cherrylove.sync.infrastructure.orm import SyncState


class DjangoSyncStateReader:
    def last_seq(self, couple_id: CoupleId) -> int:
        seq = SyncState.objects.filter(couple_id=couple_id.value).values_list("last_seq", flat=True).first()
        if seq is None:
            raise MissingSyncStateError(str(couple_id))
        return seq
