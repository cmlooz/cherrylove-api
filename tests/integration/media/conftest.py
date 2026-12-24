from __future__ import annotations

import os
import shutil

import pytest


@pytest.fixture
def ffmpeg_tools() -> None:
    """Skips without the binaries; CI sets the variable, so there a missing one fails (ADR-007 §8)."""
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if not missing:
        return
    reason = f"not installed: {', '.join(missing)}"
    if os.environ.get("CHERRYLOVE_REQUIRE_FFMPEG") == "1":
        pytest.fail(reason)
    pytest.skip(reason)
