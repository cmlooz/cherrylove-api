"""Backoffice facade for other modules (ADR-001 §3): the only door into `backoffice`.

The backoffice app registers its adapter at startup (`BackofficeConfig.ready`), so callers never import
backoffice infrastructure and this layer never imports it either.
"""

from __future__ import annotations

from dataclasses import dataclass

from cherrylove.backoffice.application.ports import SettingsReader
from cherrylove.backoffice.domain.settings import (
    AUDIO_MAX_BYTES,
    AUDIT_RETENTION_MONTHS,
    COUPLE_QUOTA_BYTES,
    DEFAULTS,
    PHOTO_MAX_BYTES,
    VIDEO_MAX_BYTES,
    InvalidSetting,
    positive_int,
)

__all__ = ["InvalidSetting", "MediaLimits", "audit_retention_months", "media_limits", "register_settings_reader"]


@dataclass(frozen=True, slots=True)
class MediaLimits:
    couple_bytes: int
    photo_bytes: int
    video_bytes: int
    audio_bytes: int


_reader: SettingsReader | None = None


def register_settings_reader(reader: SettingsReader) -> None:
    global _reader  # noqa: PLW0603 - composition-root hook, set once at startup
    _reader = reader


def media_limits() -> MediaLimits:
    """Quota per couple and size limit per file (DEC-020); avatars use the photo limit (DEC-068)."""
    values = _values(COUPLE_QUOTA_BYTES, PHOTO_MAX_BYTES, VIDEO_MAX_BYTES, AUDIO_MAX_BYTES)
    return MediaLimits(
        couple_bytes=values[COUPLE_QUOTA_BYTES],
        photo_bytes=values[PHOTO_MAX_BYTES],
        video_bytes=values[VIDEO_MAX_BYTES],
        audio_bytes=values[AUDIO_MAX_BYTES],
    )


def audit_retention_months() -> int:
    """How long audit partitions are kept (ADR-008 §5)."""
    return _values(AUDIT_RETENTION_MONTHS)[AUDIT_RETENTION_MONTHS]


def _values(*keys: str) -> dict[str, int]:
    if _reader is None:
        raise RuntimeError("the backoffice app is not ready: no SettingsReader registered")
    stored = _reader.read(keys)
    return {key: positive_int(key, stored.get(key, DEFAULTS[key])) for key in keys}
