"""The in-memory ObjectStorage fake honours the port's contract (ADR-007 §2/§8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cherrylove.media.application.ports import ObjectStorage
from tests.fakes.object_storage import InMemoryObjectStorage


@pytest.mark.req("REQ-N-SEC-06")
def test_object_storage_fake_round_trips_and_deletes_one_asset(tmp_path: Path) -> None:
    fake = InMemoryObjectStorage()
    port: ObjectStorage = fake
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_bytes(b"payload")
    for key in ("media/c/one/original", "media/c/two/original"):
        port.upload(source, key, content_type="image/jpeg", cache_control="private")

    assert port.download("media/c/one/original", target) is True
    assert target.read_bytes() == b"payload"

    port.delete_prefix("media/c/one/")
    port.delete_prefix("media/c/one/")
    assert list(fake.objects) == ["media/c/two/original"]
    assert port.download("media/c/one/original", target) is False


@pytest.mark.req("REQ-N-SEC-06")
def test_object_storage_fake_refuses_a_shallow_prefix() -> None:
    with pytest.raises(ValueError, match="one asset"):
        InMemoryObjectStorage().delete_prefix("media/c/")
