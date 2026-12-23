"""The couple's storage quota (REQ-F-MEM-10, REQ-F-ADM-05, DEC-020, ADR-007 §4)."""

from __future__ import annotations

from dataclasses import dataclass, replace

from cherrylove.media.domain.errors import QuotaExceeded
from cherrylove.shared.domain.ids import CoupleId


@dataclass(frozen=True, slots=True, kw_only=True)
class StorageQuota:
    couple_id: CoupleId
    used_bytes: int
    reserved_bytes: int
    # Effective: the couple's override, or the backoffice default.
    limit_bytes: int

    def reserve(self, size_bytes: int) -> StorageQuota:
        """Upload start; exactly at the limit is allowed."""
        if self.used_bytes + self.reserved_bytes + size_bytes > self.limit_bytes:
            raise QuotaExceeded(limit_bytes=self.limit_bytes)
        return replace(self, reserved_bytes=self.reserved_bytes + size_bytes)

    def release(self, size_bytes: int) -> StorageQuota:
        """A reservation given up: rejected, expired or deleted while pending."""
        return replace(self, reserved_bytes=self.reserved_bytes - size_bytes)

    def settle(self, *, declared_size: int, stored_bytes: int) -> StorageQuota:
        """Ready: the reservation becomes what is really stored, even if that passes the limit."""
        return replace(
            self,
            reserved_bytes=self.reserved_bytes - declared_size,
            used_bytes=self.used_bytes + stored_bytes,
        )

    def free(self, stored_bytes: int) -> StorageQuota:
        """A ready file deleted."""
        return replace(self, used_bytes=self.used_bytes - stored_bytes)
