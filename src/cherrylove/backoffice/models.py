"""Django model discovery: the models live in infrastructure/orm.py (ADR-002 §1)."""

from __future__ import annotations

from cherrylove.backoffice.infrastructure.orm import BackofficeSetting

__all__ = ["BackofficeSetting"]
