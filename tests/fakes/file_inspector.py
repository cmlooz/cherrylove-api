"""Fake FileInspector: a canned verdict, with derived files whose content is the variant name."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from cherrylove.media.domain.asset import MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant


@dataclass
class FakeFileInspector:
    variants: tuple[Variant, ...] = (Variant.DISPLAY_1600, Variant.THUMB_400)
    rejection: RejectionCode | None = None
    # Runs during the inspection: what another process does meanwhile.
    meanwhile: Callable[[], None] | None = None

    def inspect(self, source: Path, *, kind: MediaKind, content_type: str) -> Mapping[Variant, Path] | RejectionCode:
        if self.meanwhile is not None:
            self.meanwhile()
        if self.rejection is not None:
            return self.rejection
        derived = {variant: source.parent / f"{variant}.webp" for variant in self.variants}
        for variant, path in derived.items():
            path.write_bytes(variant.value.encode())
        return derived
