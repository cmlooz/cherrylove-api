"""Video and audio inspection with ffprobe and ffmpeg (REQ-F-MEM-09, ADR-007 §3/§8, DEC-068).

No Django nor boto3 here: the `images` CI job runs this module alone inside the worker image.
"""

from __future__ import annotations

import json
import logging
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from cherrylove.media.domain.asset import MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant
from cherrylove.media.infrastructure.inspection.images import MAX_PIXELS, write_webp

logger = logging.getLogger("cherrylove.media")

TIMEOUT_SECONDS = 60  # DEC-068
POSTER_BOX = 800

# The file is untrusted: a playlist renamed to `.mp4` must not make the tools read other files or URLs.
_ONLY_LOCAL_FILES = ("-protocol_whitelist", "file", "-format_whitelist")
# ffprobe gives MP4, MOV and M4A this one format name.
_MOV_FAMILY = "mov,mp4,m4a,3gp,3g2,mj2"
# SIGKILL, sent by the kernel when memory runs out. `signal.SIGKILL` does not exist on Windows.
_KILLED = -9
# ENOSPC: ffmpeg exits with its own error code, -28, and Linux keeps the last byte.
_DISK_FULL = 228


class FfmpegInspector:
    """`FileInspector` for video and audio."""

    def inspect(self, source: Path, *, kind: MediaKind, content_type: str) -> Mapping[Variant, Path] | RejectionCode:
        output = _run(
            [
                "ffprobe",
                *("-v", "error", *_ONLY_LOCAL_FILES, "mov,mp3"),
                # Reads the container only: by default it decodes frames, of any size, to complete the data.
                "-nofind_stream_info",
                "-show_entries",
                "format=format_name:format_tags=major_brand"
                ":stream=codec_type,width,height:stream_disposition=attached_pic",
                *("-of", "json", source),
            ]
        )
        if output is None:
            return RejectionCode.UNDECODABLE
        probe = json.loads(output)
        found = real_type(probe)
        if isinstance(found, RejectionCode):
            return found
        if found != content_type:
            return RejectionCode.TYPE_MISMATCH
        videos = _real_videos(probe)
        # Checked on what the container says, before a frame is decoded. MPEG-4 Part 2 gives no size there:
        # the limit of ffmpeg covers it.
        if videos and videos[0].get("width", 0) * videos[0].get("height", 0) > MAX_PIXELS:
            return RejectionCode.TOO_MANY_PIXELS
        return _poster(source) if kind is MediaKind.VIDEO else {}


def real_type(probe: Mapping[str, Any]) -> str | RejectionCode:
    """The content type the file really is, from the JSON of ffprobe."""
    container = probe.get("format", {})
    has_audio = any(stream.get("codec_type") == "audio" for stream in probe.get("streams", []))
    has_video = bool(_real_videos(probe))
    if not (has_audio or has_video):
        return RejectionCode.UNDECODABLE
    match container.get("format_name"):
        case "mp3" if has_audio:
            return "audio/mpeg"
        case name if name == _MOV_FAMILY:
            # The brand is padded with spaces; QuickTime files are `qt` or have none.
            quicktime = container.get("tags", {}).get("major_brand", "").strip() in ("qt", "")
            if has_video:
                return "video/quicktime" if quicktime else "video/mp4"
            # Audio alone in a QuickTime file is none of the accepted types.
            return RejectionCode.TYPE_MISMATCH if quicktime else "audio/mp4"
        case _:
            return RejectionCode.UNDECODABLE


def _real_videos(probe: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Video streams, without cover images."""
    return [
        stream
        for stream in probe.get("streams", [])
        if stream.get("codec_type") == "video" and stream.get("disposition", {}).get("attached_pic") != 1
    ]


def _poster(source: Path) -> Mapping[Variant, Path] | RejectionCode:
    frame = source.parent / "frame.png"
    # `V` skips cover images; autorotation stays on, so a phone video comes out upright.
    output = _run(
        [
            "ffmpeg",
            *("-nostdin", "-v", "error", *_ONLY_LOCAL_FILES, "mov"),
            # The frames can be larger than the container says.
            *("-max_pixels", str(MAX_PIXELS)),
            *("-i", source, "-map", "0:V:0", "-frames:v", "1", "-pix_fmt", "rgb24"),
            *("-c:v", "png", "-f", "image2", "-update", "1", frame),
        ]
    )
    if output is None or not frame.exists():
        return RejectionCode.UNDECODABLE
    poster = source.parent / f"{Variant.POSTER_800}.webp"
    # Closed before the folder is removed: Windows cannot delete an open file.
    with Image.open(frame, formats=("PNG",)) as image:
        write_webp(image, POSTER_BOX, poster)
    return {Variant.POSTER_800: poster}


def _run(command: Sequence[str | Path]) -> bytes | None:
    """The tool's stdout, or None when it could not handle the file. A missing binary, a killed tool or a full
    disk raises: that is ours."""
    try:
        done = subprocess.run(  # noqa: S603 - our own argument list, no shell
            command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=TIMEOUT_SECONDS
        )
    # Never the error message nor stderr: they can quote file data.
    except subprocess.CalledProcessError as error:
        if error.returncode in (_KILLED, _DISK_FULL):
            raise
        logger.warning("%s failed with exit code %d", command[0], error.returncode)
        return None
    except subprocess.TimeoutExpired:
        logger.warning("%s ran out of time", command[0])
        return None
    return done.stdout
