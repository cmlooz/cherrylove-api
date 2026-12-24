"""Django discovery shim (ADR-002 §1): the ORM models live in infrastructure."""

from __future__ import annotations

from cherrylove.media.infrastructure.orm import MediaAsset, MediaStorage

__all__ = ["MediaAsset", "MediaStorage"]
