"""Media ports. `ObjectStorage` is the only way to reach stored bytes (ADR-007 §2/§8)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from cherrylove.media.domain.asset import MediaAsset, MediaKind, RejectionCode
from cherrylove.media.domain.keys import MediaId, Variant
from cherrylove.media.domain.quota import StorageQuota
from cherrylove.shared.domain.ids import CoupleId


@dataclass(frozen=True)
class PresignedPost:
    url: str
    fields: dict[str, str]


class ObjectStorage(Protocol):
    def presign_post(self, key: str, *, content_type: str, size_bytes: int, expires_in: timedelta) -> PresignedPost:
        """Client upload whose policy pins the key, the Content-Type and the exact size (ADR-007 §2)."""
        ...

    def presign_get(self, key: str, *, expires_in: timedelta) -> str:
        """Short-lived URL for the client to read one object (ADR-007 §5)."""
        ...

    def download(self, key: str, destination: Path) -> bool:
        """Write the object to `destination`; False when the key does not exist. Every other storage failure
        propagates as is, so the job retries it."""
        ...

    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None:
        """Delete every object under `prefix`; safe to repeat. Raise `ValueError`, before touching storage,
        for a prefix that does not identify one asset."""
        ...


class FileInspector(Protocol):
    def inspect(self, source: Path, *, kind: MediaKind, content_type: str) -> Mapping[Variant, Path] | RejectionCode:
        """Open the uploaded file and derive its variants, all WebP, in the folder of `source`, which the
        caller deletes. A problem of the file is returned as a `RejectionCode`; a problem of ours (missing
        binary, killed tool, full disk) is raised, so the job retries.
        """
        ...


class MediaAssetRepository(Protocol):
    """Couple-scoped (ADR-005 §3). Lock order everywhere: asset, then storage."""

    def add(self, asset: MediaAsset) -> bool:
        """Insert the asset; False, with nothing written, when its ID is already taken (by any couple)."""
        ...

    def get_for_update(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None:
        """Lock and return the asset in any status."""
        ...

    def get_many_for_update(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        """Lock the couple's assets among `media_ids`, in any status, with one query ordered by ID."""
        ...

    def save(self, asset: MediaAsset) -> None: ...

    def remove(self, asset: MediaAsset) -> None:
        """Delete the row, so the ID can start a new upload."""
        ...

    def get(self, couple_id: CoupleId, media_id: MediaId) -> MediaAsset | None: ...

    def get_many(self, couple_id: CoupleId, media_ids: Collection[MediaId]) -> list[MediaAsset]:
        """The couple's assets among `media_ids`, in any status and order, with one query (REQ-N-PERF-02)."""
        ...


class MediaStorageRepository(Protocol):
    def get_for_update(self, couple_id: CoupleId) -> StorageQuota:
        """Lock and return the couple's quota, creating its row on first use (ADR-007 §4)."""
        ...

    def save(self, quota: StorageQuota) -> None:
        """Write the counters; the limit override is never written from here."""
        ...


class DueMediaQuery(Protocol):
    """IDs of the assets of every couple that a clean-up has to look at, oldest first (DEC-071)."""

    def stale_reservations(self, now: datetime) -> list[tuple[CoupleId, MediaId]]: ...

    def never_attached(self, now: datetime) -> list[tuple[CoupleId, MediaId]]: ...

    def validation_to_retry(self, now: datetime) -> list[tuple[CoupleId, MediaId]]: ...

    def validation_overdue(self, now: datetime) -> list[tuple[CoupleId, MediaId]]: ...
