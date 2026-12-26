from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol


class SettingsReader(Protocol):
    def read(self, keys: Sequence[str]) -> Mapping[str, object]:
        """The stored values of `keys`; a key without a row is absent."""
        ...
