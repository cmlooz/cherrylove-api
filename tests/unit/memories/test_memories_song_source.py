"""The link parsers and the source union (REQ-F-SONG-05/06, REQ-N-LEG-01, DEC-075, DEC-081)."""

from __future__ import annotations

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from cherrylove.memories.domain.song_source import SongSource, SourceType, parse_spotify, parse_youtube
from cherrylove.shared.domain.errors import FieldError

TRACK = "4uLU6hMCjMI75M1A2tKUQC"
VIDEO = "dQw4w9WgXcQ"


@pytest.mark.req("REQ-F-SONG-06")
@pytest.mark.parametrize(
    ("text", "stored"),
    [
        (f"https://open.spotify.com/track/{TRACK}", f"track:{TRACK}"),
        (f"https://OPEN.Spotify.COM/playlist/{TRACK}/", f"playlist:{TRACK}"),
        (f"https://open.spotify.com/intl-es/track/{TRACK}?si=abc#top", f"track:{TRACK}"),
        (f"spotify:track:{TRACK}", f"track:{TRACK}"),
        (f"spotify:playlist:{TRACK}", f"playlist:{TRACK}"),
        (f"track:{TRACK}", f"track:{TRACK}"),
        (f"playlist:{TRACK}", f"playlist:{TRACK}"),
    ],
)
def test_accepted_spotify_forms(text: str, stored: str) -> None:
    assert parse_spotify(text) == stored
    assert parse_spotify(stored) == stored


@pytest.mark.req("REQ-F-SONG-06", "REQ-N-LEG-01")
@pytest.mark.parametrize(
    "text",
    [
        TRACK,
        f"album:{TRACK}",
        f"spotify:user:someone:playlist:{TRACK}",
        f"track:{TRACK[:-1]}",
        f"track:{TRACK}x",
        f"https://open.spotify.com/album/{TRACK}",
        f"https://open.spotify.com/embed/track/{TRACK}",
        f"https://open.spotify.com/intl-ES/track/{TRACK}",
        f"https://open.spotify.com/track/{TRACK}//",
        f"https://spotify.link/{TRACK}",
        f"https://open.spotify.com.example.com/track/{TRACK}",
        f"https://open.spotify.com@evil.com/track/{TRACK}",
        f"https://user@open.spotify.com/track/{TRACK}",
        f"https://open.spotify.com:443/track/{TRACK}",
        f"http://open.spotify.com/track/{TRACK}",
        f"https://open.spotify.com/tr\tack/{TRACK}",
        f"https://open.spotify.com/track/{TRACK}\n",
        f" track:{TRACK}",
        f"https://open.spotify.com/track/{TRACK}?x=\u00f1",
        "https://[open.spotify.com",
        "",
    ],
)
def test_refused_spotify_forms(text: str) -> None:
    assert parse_spotify(text) is None


@pytest.mark.req("REQ-F-SONG-06")
@pytest.mark.parametrize(
    "text",
    [
        VIDEO,
        f"https://youtube.com/watch?v={VIDEO}",
        f"https://WWW.YouTube.com/watch/?list=abc&v={VIDEO}&t=3#x",
        f"https://m.youtube.com/shorts/{VIDEO}",
        f"https://music.youtube.com/watch?v={VIDEO}",
        f"https://www.youtube.com/embed/{VIDEO}/",
        f"https://www.youtube.com/live/{VIDEO}?feature=share",
        f"https://youtu.be/{VIDEO}?si=abc",
    ],
)
def test_accepted_youtube_forms(text: str) -> None:
    assert parse_youtube(text) == VIDEO


@pytest.mark.req("REQ-F-SONG-06", "REQ-N-LEG-01")
@pytest.mark.parametrize(
    "text",
    [
        VIDEO[:-1],
        f"{VIDEO}x",
        "https://www.youtube.com/watch",
        f"https://www.youtube.com/watch?v={VIDEO}&v={VIDEO}",
        f"https://www.youtube.com/watch?v&v={VIDEO}",
        f"https://www.youtube.com/v/{VIDEO}",
        f"https://youtube.com.example.com/watch?v={VIDEO}",
        f"https://youtu.be@evil.com/{VIDEO}",
        f"https://youtu.be:443/{VIDEO}",
        f"http://youtu.be/{VIDEO}",
        f"https://youtu.be/{VIDEO}/more",
        f"https://youtu.be/{VIDEO}\r",
        "https://youtu.be",
    ],
)
def test_refused_youtube_forms(text: str) -> None:
    assert parse_youtube(text) is None


@pytest.mark.req("REQ-F-SONG-06")
@given(st.one_of(st.text(), st.text().map("https://open.spotify.com/track/".__add__), st.text().map(VIDEO.__add__)))
def test_whatever_is_accepted_parses_to_itself(text: str) -> None:
    for parse in (parse_spotify, parse_youtube):
        stored = parse(text)
        assert stored is None or parse(stored) == stored


@pytest.mark.req("REQ-N-LEG-01")
@given(st.from_regex(r"[a-z0-9-]{1,12}\.(com|net|io)", fullmatch=True))
def test_a_host_that_only_starts_like_an_allowed_one_is_refused(suffix: str) -> None:
    assert parse_spotify(f"https://open.spotify.com.{suffix}/track/{TRACK}") is None
    assert parse_youtube(f"https://youtu.be.{suffix}/{VIDEO}") is None


@pytest.mark.req("REQ-F-SONG-05")
def test_the_constructors_give_each_type_its_one_field() -> None:
    media_id = uuid.uuid7()
    assert SongSource.upload(media_id) == SongSource(SourceType.UPLOAD, media_id=media_id)
    assert SongSource.audio_url("https://example.com/a.mp3").url == "https://example.com/a.mp3"
    assert SongSource.spotify(f"spotify:track:{TRACK}").provider_ref == f"track:{TRACK}"
    assert SongSource.youtube(f"https://youtu.be/{VIDEO}").provider_ref == VIDEO


@pytest.mark.req("REQ-F-SONG-06")
@pytest.mark.parametrize(
    ("build", "text", "pointer", "code"),
    [
        (SongSource.audio_url, "http://example.com/a.mp3", "/source/url", "not_https"),
        (SongSource.audio_url, "HTTPS://example.com/a.mp3", "/source/url", "not_https"),
        (SongSource.spotify, TRACK, "/source/provider_ref", "unsupported_provider_url"),
        (SongSource.youtube, "https://vimeo.com/1", "/source/provider_ref", "unsupported_provider_url"),
    ],
)
def test_a_refused_link_is_a_field_error(build: object, text: str, pointer: str, code: str) -> None:
    assert callable(build)
    with pytest.raises(FieldError) as raised:
        build(text)
    assert (raised.value.pointer, raised.value.field_code) == (pointer, code)


@pytest.mark.req("REQ-F-SONG-05")
@pytest.mark.parametrize(
    ("kind", "media_id", "url", "provider_ref"),
    [
        (SourceType.UPLOAD, None, None, None),
        (SourceType.UPLOAD, uuid.uuid7(), "https://example.com/a.mp3", None),
        (SourceType.AUDIO_URL, None, None, VIDEO),
        (SourceType.AUDIO_URL, None, "http://example.com/a.mp3", None),
        (SourceType.SPOTIFY, None, None, f"spotify:track:{TRACK}"),
        (SourceType.YOUTUBE, None, None, f"https://youtu.be/{VIDEO}"),
        (SourceType.YOUTUBE, uuid.uuid7(), None, VIDEO),
    ],
)
def test_an_illegal_form_cannot_exist(
    kind: SourceType, media_id: uuid.UUID | None, url: str | None, provider_ref: str | None
) -> None:
    with pytest.raises(ValueError, match=r"source|URL|stored form"):
        SongSource(kind, media_id=media_id, url=url, provider_ref=provider_ref)
