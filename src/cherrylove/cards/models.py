"""Django discovery shim (ADR-002 §1): the ORM models live in infrastructure."""

from __future__ import annotations

from cherrylove.cards.infrastructure.orm import Card

__all__ = ["Card"]
