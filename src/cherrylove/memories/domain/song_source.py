"""Where the audio of a song comes from: a closed union that only exists in a legal form (REQ-F-SONG-05/06,
REQ-N-LEG-01, ADR-007 §6, DEC-075, DEC-081).

External music is only referenced, never downloaded, so a link is reduced to the ID its player needs.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from urllib.parse import SplitResult, parse_qs, urlsplit

from cherrylove.shared.domain.errors import FieldError

HTTPS_PREFIX = "https://"
# Google does not document the length of a video ID; every one seen so far has 11 characters.
YOUTUBE_ID_LENGTH = 11

_SPOTIFY_ID = "[A-Za-z0-9]{22}"
_SPOTIFY_URI = re.compile(rf"(?:spotify:)?((?:track|playlist):{_SPOTIFY_ID})")
_SPOTIFY_PATH = re.compile(rf"(?:/intl-[a-z]{{2}})?/(track|playlist)/({_SPOTIFY_ID})")
_SPOTIFY_HOSTS = frozenset({"open.spotify.com"})

_YOUTUBE_ID = re.compile(rf"[A-Za-z0-9_-]{{{YOUTUBE_ID_LENGTH}}}")
_YOUTUBE_PATH = re.compile(r"/(?:shorts|embed|live)/([^/]+)")
_YOUTUBE_SHORT_HOST = "youtu.be"
_YOUTUBE_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", _YOUTUBE_SHORT_HOST}
)


def _is_clean(text: str) -> bool:
    # `urlsplit` drops tabs and line breaks in silence, so they are refused before it sees them.
    return text.isascii() and text.isprintable() and " " not in text


def _https_link(text: str, hosts: Collection[str]) -> SplitResult | None:
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    # The whole netloc, so user info and ports are refused with the foreign hosts.
    return parts if parts.scheme == "https" and parts.netloc.lower() in hosts else None


def parse_spotify(text: str) -> str | None:
    """`track:<id>` or `playlist:<id>`; None when the text does not say which one and its ID."""
    if not _is_clean(text):
        return None
    if uri := _SPOTIFY_URI.fullmatch(text):
        return uri[1]
    parts = _https_link(text, _SPOTIFY_HOSTS)
    if parts is None:
        return None
    found = _SPOTIFY_PATH.fullmatch(parts.path.removesuffix("/"))
    return None if found is None else f"{found[1]}:{found[2]}"


def _youtube_candidate(parts: SplitResult) -> str:
    path = parts.path.removesuffix("/")
    if parts.netloc.lower() == _YOUTUBE_SHORT_HOST:
        return path.removeprefix("/")
    if path == "/watch":
        videos = parse_qs(parts.query, keep_blank_values=True).get("v", [])
        return videos[0] if len(videos) == 1 else ""
    found = _YOUTUBE_PATH.fullmatch(path)
    return "" if found is None else found[1]


def parse_youtube(text: str) -> str | None:
    """The video ID, from a link or as written; None otherwise."""
    if not _is_clean(text):
        return None
    if _YOUTUBE_ID.fullmatch(text):
        return text
    parts = _https_link(text, _YOUTUBE_HOSTS)
    if parts is None:
        return None
    candidate = _youtube_candidate(parts)
    return candidate if _YOUTUBE_ID.fullmatch(candidate) else None


class SourceType(StrEnum):
    UPLOAD = "upload"
    AUDIO_URL = "audio_url"
    SPOTIFY = "spotify"
    YOUTUBE = "youtube"


# The one field each type carries.
SOURCE_FIELD = MappingProxyType(
    {
        SourceType.UPLOAD: "media_id",
        SourceType.AUDIO_URL: "url",
        SourceType.SPOTIFY: "provider_ref",
        SourceType.YOUTUBE: "provider_ref",
    }
)
_PARSERS = MappingProxyType({SourceType.SPOTIFY: parse_spotify, SourceType.YOUTUBE: parse_youtube})


@dataclass(frozen=True, slots=True)
class SongSource:
    type: SourceType
    media_id: uuid.UUID | None = None
    url: str | None = None
    provider_ref: str | None = None

    def __post_init__(self) -> None:
        values = {"media_id": self.media_id, "url": self.url, "provider_ref": self.provider_ref}
        if [name for name, value in values.items() if value is not None] != [SOURCE_FIELD[self.type]]:
            raise ValueError(f"a {self.type} source carries only {SOURCE_FIELD[self.type]}")
        if self.url is not None and not self.url.startswith(HTTPS_PREFIX):
            raise ValueError("an audio URL starts with https://")
        if self.provider_ref is not None and _PARSERS[self.type](self.provider_ref) != self.provider_ref:
            raise ValueError("a provider reference is kept in its stored form")

    @classmethod
    def upload(cls, media_id: uuid.UUID) -> SongSource:
        return cls(SourceType.UPLOAD, media_id=media_id)

    @classmethod
    def audio_url(cls, url: str) -> SongSource:
        if not url.startswith(HTTPS_PREFIX):
            raise FieldError("/source/url", "not_https")
        return cls(SourceType.AUDIO_URL, url=url)

    @classmethod
    def spotify(cls, text: str) -> SongSource:
        return cls._provider(SourceType.SPOTIFY, text)

    @classmethod
    def youtube(cls, text: str) -> SongSource:
        return cls._provider(SourceType.YOUTUBE, text)

    @classmethod
    def _provider(cls, kind: SourceType, text: str) -> SongSource:
        reference = _PARSERS[kind](text)
        if reference is None:
            raise FieldError("/source/provider_ref", "unsupported_provider_url")
        return cls(kind, provider_ref=reference)
