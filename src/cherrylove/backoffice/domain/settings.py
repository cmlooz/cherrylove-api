"""Setting keys and their defaults (REQ-F-ADM-05, DEC-020, ADR-007 §4, ADR-008 §5).

Avatars have no key of their own: they use the photo limit (DEC-068).
"""

from __future__ import annotations

from typing import Final

_MIB: Final = 1024 * 1024
_GIB: Final = 1024 * _MIB

COUPLE_QUOTA_BYTES: Final = "media.couple_quota_bytes"
PHOTO_MAX_BYTES: Final = "media.photo_max_bytes"
VIDEO_MAX_BYTES: Final = "media.video_max_bytes"
AUDIO_MAX_BYTES: Final = "media.audio_max_bytes"
AUDIT_RETENTION_MONTHS: Final = "audit.retention_months"

DEFAULTS: Final[dict[str, int]] = {
    COUPLE_QUOTA_BYTES: 5 * _GIB,
    PHOTO_MAX_BYTES: 20 * _MIB,
    VIDEO_MAX_BYTES: 200 * _MIB,
    AUDIO_MAX_BYTES: 30 * _MIB,
    AUDIT_RETENTION_MONTHS: 12,
}


class InvalidSetting(RuntimeError):
    """A stored value is not a positive integer: the configuration is broken, so no silent default."""


def positive_int(key: str, value: object) -> int:
    # bool is a subclass of int, and `true` is not a limit.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidSetting(f"backoffice setting {key!r} must be a positive integer, got {value!r}")
    return value
