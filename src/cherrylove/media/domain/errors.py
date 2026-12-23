"""Media domain errors (ADR-010 §2; codes from the contract ErrorCode)."""

from __future__ import annotations

from cherrylove.shared.domain.errors import DomainError, FieldError


class FileTooLarge(DomainError):
    """REQ-F-MEM-09, DEC-020: over the per-file limit; params `limit_bytes`."""

    code = "file_too_large"
    status = 409


class QuotaExceeded(DomainError):
    """REQ-F-MEM-10, DEC-020: over the couple's quota; params `limit_bytes`."""

    code = "quota_exceeded"
    status = 409


class MediaRejected(DomainError):
    """ADR-007 §3: the file failed validation; params `rejection_code`."""

    code = "media_rejected"
    status = 409


class InvalidAssetTransition(Exception):
    """A transition from the wrong status: a caller bug, not a domain answer, so the handler logs it as a 500."""


class MediaIdTaken(FieldError):
    """DEC-065: every used ID gets this one answer, whoever holds it, so existence never leaks."""

    def __init__(self) -> None:
        super().__init__("/media_id", "invalid_media")
