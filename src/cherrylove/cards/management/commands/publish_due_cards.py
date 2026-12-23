"""Django discovery shim: the command lives in cards.interfaces (ADR-002 §1)."""

from __future__ import annotations

from cherrylove.cards.interfaces.cli import PublishDueCardsCommand as Command

__all__ = ["Command"]
