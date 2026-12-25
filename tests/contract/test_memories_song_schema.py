"""The four song source components come from our serializers, not from the contract (ADR-003 §2, DEC-048)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import spectacular_settings

from scripts.contract_drift import load, normalize

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ("SongSourceUpload", "SongSourceAudioUrl", "SongSourceSpotify", "SongSourceYoutube")


@pytest.mark.req("REQ-F-SONG-05", "REQ-N-ARC-03")
def test_the_source_components_equal_the_contract_without_the_copying_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spectacular_settings, "POSTPROCESSING_HOOKS", [])
    generator = SchemaGenerator()  # type: ignore[no-untyped-call]  # drf-spectacular ships no annotations here
    generated: dict[str, Any] = generator.get_schema(request=None, public=True)  # type: ignore[no-untyped-call]
    approved = load(ROOT / "contract" / "openapi.v1.yaml")

    for name in COMPONENTS:
        ours = generated["components"]["schemas"][name]
        theirs = approved["components"]["schemas"][name]
        assert normalize(generated, ours) == normalize(approved, theirs), name
