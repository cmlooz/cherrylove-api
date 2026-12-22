"""Cards domain errors (ADR-010 §2; codes from the contract ErrorCode)."""

from __future__ import annotations

from cherrylove.shared.domain.errors import DomainError


class CardAlreadyPublished(DomainError):
    """REQ-F-CARD-07: a published card is read-only."""

    code = "card_already_published"
    status = 409
