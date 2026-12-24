from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from cherrylove.backoffice.application import public


class _Stored:
    def __init__(self, values: Mapping[str, object]) -> None:
        self.values = values

    def read(self, keys: Sequence[str]) -> Mapping[str, object]:
        return {key: self.values[key] for key in keys if key in self.values}


@pytest.mark.req("REQ-F-ADM-05")
def test_without_rows_the_limits_are_the_defaults_in_binary_units(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(public, "_reader", _Stored({}))

    assert public.media_limits() == public.MediaLimits(
        couple_bytes=5_368_709_120,
        photo_bytes=20_971_520,
        video_bytes=209_715_200,
        audio_bytes=31_457_280,
    )
    assert public.audit_retention_months() == 12


@pytest.mark.req("REQ-F-ADM-05")
@pytest.mark.parametrize("value", [0, -1, True, False, 1.5, "20", None])
def test_a_stored_value_that_is_not_a_positive_integer_raises(monkeypatch: pytest.MonkeyPatch, value: object) -> None:
    monkeypatch.setattr(public, "_reader", _Stored({"media.photo_max_bytes": value, "audit.retention_months": value}))

    with pytest.raises(public.InvalidSetting, match=r"media\.photo_max_bytes"):
        public.media_limits()
    with pytest.raises(public.InvalidSetting, match=r"audit\.retention_months"):
        public.audit_retention_months()
