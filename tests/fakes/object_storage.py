"""In-memory ObjectStorage: same semantics as the S3 adapter (ADR-007 §2/§8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from cherrylove.media.application.ports import PresignedPost
from cherrylove.media.domain.keys import require_asset_prefix


@dataclass(frozen=True)
class StoredObject:
    content: bytes
    content_type: str
    cache_control: str


@dataclass
class InMemoryObjectStorage:
    objects: dict[str, StoredObject] = field(default_factory=dict)

    def presign_post(self, key: str, *, content_type: str, size_bytes: int, expires_in: timedelta) -> PresignedPost:
        return PresignedPost(url="https://storage.invalid/bucket", fields={"key": key, "Content-Type": content_type})

    def presign_get(self, key: str, *, expires_in: timedelta) -> str:
        return f"https://storage.invalid/bucket/{key}?expires={int(expires_in.total_seconds())}"

    def download(self, key: str, destination: Path) -> bool:
        if key not in self.objects:
            return False
        destination.write_bytes(self.objects[key].content)
        return True

    def upload(self, source: Path, key: str, *, content_type: str, cache_control: str) -> None:
        self.objects[key] = StoredObject(source.read_bytes(), content_type, cache_control)

    def delete_prefix(self, prefix: str) -> None:
        require_asset_prefix(prefix)
        for key in [key for key in self.objects if key.startswith(prefix)]:
            del self.objects[key]
