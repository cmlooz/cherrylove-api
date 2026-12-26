"""Video and audio inspection with the real tools (IMPL-API-001 F4.6; REQ-F-MEM-09, ADR-007 §3, DEC-068)."""

from __future__ import annotations

import struct
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from cherrylove.media.domain.asset import MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant
from cherrylove.media.infrastructure.inspection import audio_video
from cherrylove.media.infrastructure.inspection.audio_video import FfmpegInspector
from tests.integration.media.media_factories import make_audio, make_video, run_ffmpeg

pytestmark = [pytest.mark.integration, pytest.mark.req("REQ-F-MEM-09"), pytest.mark.usefixtures("ffmpeg_tools")]


def _inspect(
    path: Path, content_type: str = "video/mp4", kind: MediaKind = MediaKind.VIDEO
) -> Mapping[Variant, Path] | RejectionCode:
    return FfmpegInspector().inspect(path, kind=kind, content_type=content_type)


def _poster_size(path: Path, content_type: str = "video/mp4") -> tuple[int, int]:
    result = _inspect(path, content_type)
    assert not isinstance(result, RejectionCode), result
    assert list(result) == [Variant.POSTER_800]
    with Image.open(result[Variant.POSTER_800]) as poster:
        assert poster.format == "WEBP"
        return poster.size


@pytest.mark.parametrize(("container", "content_type"), [("mp4", "video/mp4"), ("mov", "video/quicktime")])
def test_the_video_types_are_accepted_with_a_poster(tmp_path: Path, container: str, content_type: str) -> None:
    path = make_video(tmp_path / "upload", container=container)
    assert _poster_size(path, content_type) == (64, 32)  # never enlarged


@pytest.mark.parametrize(("container", "content_type"), [("mp3", "audio/mpeg"), ("ipod", "audio/mp4")])
def test_the_audio_types_are_accepted_without_variants(tmp_path: Path, container: str, content_type: str) -> None:
    path = make_audio(tmp_path / "upload", container=container)
    assert _inspect(path, content_type, MediaKind.AUDIO) == {}


def test_a_large_poster_fits_the_box_keeping_proportions(tmp_path: Path) -> None:
    assert _poster_size(make_video(tmp_path / "upload", size="1000x500")) == (800, 400)


def test_a_rotated_video_gets_an_upright_poster(tmp_path: Path) -> None:
    flat = make_video(tmp_path / "flat.mp4")
    path = tmp_path / "upload"
    run_ffmpeg("-display_rotation", "90", "-i", flat, "-c", "copy", "-f", "mp4", path)
    assert _poster_size(path) == (32, 64)


@pytest.mark.parametrize(("container", "declared"), [("mp4", "video/quicktime"), ("mov", "video/mp4")])
def test_mp4_and_mov_are_told_apart(tmp_path: Path, container: str, declared: str) -> None:
    path = make_video(tmp_path / "upload", container=container)
    assert _inspect(path, declared) is RejectionCode.TYPE_MISMATCH


def test_audio_declared_as_video_is_a_mismatch(tmp_path: Path) -> None:
    path = make_audio(tmp_path / "upload", container="ipod")
    assert _inspect(path) is RejectionCode.TYPE_MISMATCH


def test_an_mp3_with_a_cover_is_audio(tmp_path: Path) -> None:
    cover = tmp_path / "cover.png"
    Image.new("RGB", (32, 32), (255, 0, 0)).save(cover)
    path = make_audio(tmp_path / "upload", cover=cover)
    assert _inspect(path, "audio/mpeg", MediaKind.AUDIO) == {}


def test_a_renamed_text_file_is_undecodable(tmp_path: Path) -> None:
    path = tmp_path / "upload.mp4"
    path.write_text("this is not a video", encoding="utf-8")
    assert _inspect(path) is RejectionCode.UNDECODABLE


HLS = "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nreal.mp4\n#EXT-X-ENDLIST\n"
FFCONCAT = "ffconcat version 1.0\nfile 'real.mp4'\n"


@pytest.mark.parametrize("playlist", [HLS, FFCONCAT], ids=["hls", "ffconcat"])
def test_a_playlist_cannot_reach_another_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, playlist: str) -> None:
    def opened(probe: object) -> None:
        raise AssertionError("ffprobe followed the playlist")

    monkeypatch.setattr(audio_video, "real_type", opened)
    make_video(tmp_path / "real.mp4")
    path = tmp_path / "upload.mp4"
    path.write_text(playlist, encoding="utf-8")
    assert _inspect(path) is RejectionCode.UNDECODABLE


def test_a_truncated_mp4_is_undecodable(tmp_path: Path) -> None:
    path = make_video(tmp_path / "upload")
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    assert _inspect(path) is RejectionCode.UNDECODABLE


@pytest.mark.parametrize("tool", ["ffprobe", "ffmpeg"])
def test_a_tool_out_of_time_is_undecodable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    path = make_video(tmp_path / "upload")
    run = subprocess.run

    def slow(command: list[str], **options: Any) -> Any:
        if command[0] == tool:
            raise subprocess.TimeoutExpired(command, options["timeout"])
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", slow)
    assert _inspect(path) is RejectionCode.UNDECODABLE


# -9 is the kernel out of memory; 228 is ffmpeg with no space left for the frame.
@pytest.mark.parametrize(("tool", "exit_code"), [("ffprobe", -9), ("ffmpeg", -9), ("ffmpeg", 228)])
def test_a_tool_stopped_by_our_machine_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, exit_code: int
) -> None:
    path = make_video(tmp_path / "upload")
    run = subprocess.run

    def stopped(command: list[str], **options: Any) -> Any:
        if command[0] == tool:
            raise subprocess.CalledProcessError(exit_code, command)
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", stopped)
    with pytest.raises(subprocess.CalledProcessError):
        _inspect(path)


def test_a_missing_binary_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = make_video(tmp_path / "upload")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        _inspect(path)


def _png_video(path: Path, *, says: tuple[int, int]) -> Path:
    """A MOV with one PNG frame of 64x32 whose container gives another size."""
    run_ffmpeg("-f", "lavfi", "-i", "color=red:size=64x32:rate=1", "-frames:v", "1", "-c:v", "png", "-f", "mov", path)
    content = bytearray(path.read_bytes())
    # Width and height in the sample entry: 28 bytes after the start of its codec name.
    size = content.index(b"png ", content.index(b"stsd")) + 28
    assert content[size : size + 4] == struct.pack(">HH", 64, 32)
    content[size : size + 4] = struct.pack(">HH", *says)
    path.write_bytes(content)
    return path


def test_ffprobe_decodes_no_frame(tmp_path: Path) -> None:
    path = _png_video(tmp_path / "upload", says=(12000, 12000))
    # Decoding would have found the real size, which is accepted.
    assert _inspect(path, "video/quicktime") is RejectionCode.TOO_MANY_PIXELS


def test_frames_larger_than_the_container_says_are_not_decoded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _png_video(tmp_path / "upload", says=(8, 8))
    monkeypatch.setattr(audio_video, "MAX_PIXELS", 64 * 32 - 1)
    assert _inspect(path, "video/quicktime") is RejectionCode.UNDECODABLE
    monkeypatch.setattr(audio_video, "MAX_PIXELS", 64 * 32)
    assert _poster_size(path, "video/quicktime") == (64, 32)


def test_too_many_pixels_are_refused_before_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _png_video(tmp_path / "upload", says=(64, 32))
    monkeypatch.setattr(audio_video, "MAX_PIXELS", 100)
    run = subprocess.run
    tools: list[str] = []

    def spy(command: list[str], **options: Any) -> Any:
        tools.append(command[0])
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", spy)
    assert _inspect(path, "video/quicktime") is RejectionCode.TOO_MANY_PIXELS
    assert tools == ["ffprobe"]
