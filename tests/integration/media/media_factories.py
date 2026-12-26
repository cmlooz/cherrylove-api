"""Builders for media table tests."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.media.domain.asset import MediaAsset, MediaKind
from cherrylove.media.domain.keys import MediaId
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.integration.cards.factories import CREATED_AT, make_couple, make_user


def member() -> tuple[Couple, User]:
    """A couple with one member; the email is unique because transaction tests leave their rows behind."""
    user = make_user(f"m.{uuid.uuid4().hex}@example.com")
    return make_couple(user), user


def new_asset(couple: Couple, owner: User, *, size_bytes: int = 100, media_id: MediaId | None = None) -> MediaAsset:
    return MediaAsset.start(
        id=media_id or MediaId(uuid.uuid7()),
        couple_id=CoupleId(couple.id),
        owner_id=UserId(owner.id),
        kind=MediaKind.PHOTO,
        content_type="image/jpeg",
        size_bytes=size_bytes,
        now=CREATED_AT,
    )


_AUDIO_CODECS = {"mp3": "libmp3lame", "ipod": "aac", "mp4": "aac", "mov": "aac"}


def run_ffmpeg(*args: str | Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *args], check=True)


def make_video(destination: Path, *, container: str = "mp4", size: str = "64x32") -> Path:
    """One second of picture and tone, with encoders every ffmpeg build we use has."""
    run_ffmpeg(
        *("-f", "lavfi", "-i", f"testsrc=size={size}:duration=1:rate=5"),
        *("-f", "lavfi", "-i", "sine=duration=1"),
        *("-c:v", "mpeg4", "-c:a", "aac", "-shortest", "-f", container, destination),
    )
    return destination


def make_audio(destination: Path, *, container: str = "mp3", cover: Path | None = None) -> Path:
    """One second of tone; `ipod` is the muxer of M4A."""
    picture: tuple[str | Path, ...] = ()
    if cover is not None:
        picture = ("-i", cover, "-map", "0", "-map", "1", "-c:v", "png", "-disposition:v", "attached_pic")
    run_ffmpeg(
        *("-f", "lavfi", "-i", "sine=duration=1"),
        *picture,
        *("-c:a", _AUDIO_CODECS[container], "-f", container, destination),
    )
    return destination
