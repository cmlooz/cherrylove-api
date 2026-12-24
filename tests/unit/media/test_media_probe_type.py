"""The real type read from the JSON of ffprobe (IMPL-API-001 F4.6; REQ-F-MEM-09, DEC-068)."""

from __future__ import annotations

from typing import Any

import pytest

from cherrylove.media.domain.asset import RejectionCode
from cherrylove.media.infrastructure.inspection.audio_video import real_type

pytestmark = pytest.mark.req("REQ-F-MEM-09")

MOV = "mov,mp4,m4a,3gp,3g2,mj2"
VIDEO = {"codec_type": "video", "width": 64, "height": 32, "disposition": {"attached_pic": 0}}
AUDIO = {"codec_type": "audio", "disposition": {"attached_pic": 0}}
COVER = {"codec_type": "video", "width": 32, "height": 32, "disposition": {"attached_pic": 1}}
DATA = {"codec_type": "data", "disposition": {"attached_pic": 0}}


def _probe(format_name: str, *streams: dict[str, Any], brand: str | None = None) -> dict[str, Any]:
    tags = {} if brand is None else {"major_brand": brand}
    return {"streams": list(streams), "format": {"format_name": format_name, "tags": tags}}


@pytest.mark.parametrize(
    ("probe", "expected"),
    [
        (_probe(MOV, VIDEO, AUDIO, brand="isom"), "video/mp4"),
        (_probe(MOV, VIDEO, brand="mp42"), "video/mp4"),
        (_probe(MOV, VIDEO, AUDIO, brand="qt  "), "video/quicktime"),
        (_probe(MOV, VIDEO), "video/quicktime"),
        (_probe(MOV, AUDIO, brand="M4A "), "audio/mp4"),
        (_probe(MOV, AUDIO, COVER, brand="M4A "), "audio/mp4"),
        (_probe(MOV, AUDIO, brand="qt  "), RejectionCode.TYPE_MISMATCH),
        (_probe(MOV, AUDIO), RejectionCode.TYPE_MISMATCH),
        (_probe("mp3", AUDIO), "audio/mpeg"),
        (_probe("mp3", AUDIO, COVER), "audio/mpeg"),
        (_probe("mp3", COVER), RejectionCode.UNDECODABLE),
        (_probe(MOV, COVER, brand="isom"), RejectionCode.UNDECODABLE),
        (_probe(MOV, brand="isom"), RejectionCode.UNDECODABLE),
        (_probe(MOV, DATA, brand="isom"), RejectionCode.UNDECODABLE),
        ({}, RejectionCode.UNDECODABLE),
    ],
)
def test_the_real_type(probe: dict[str, Any], expected: str) -> None:
    assert real_type(probe) == expected
