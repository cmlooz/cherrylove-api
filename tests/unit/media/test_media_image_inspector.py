"""Photo and avatar inspection with Pillow (IMPL-API-001 F4.5; REQ-F-MEM-09, ADR-007 §3, DEC-068)."""

from __future__ import annotations

from collections.abc import Mapping
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import ExifTags, Image, ImageCms, ImageFile

from cherrylove.media.domain.asset import MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant
from cherrylove.media.infrastructure.inspection import images
from cherrylove.media.infrastructure.inspection.images import PillowInspector

pytestmark = pytest.mark.req("REQ-F-MEM-09")

RED, BLUE = (255, 0, 0), (0, 0, 255)


def _file(folder: Path, image: Image.Image, format: str = "JPEG", **options: Any) -> Path:
    path = folder / "upload"
    image.save(path, format, **options)
    return path


def _inspect(
    path: Path, content_type: str = "image/jpeg", kind: MediaKind = MediaKind.PHOTO
) -> Mapping[Variant, Path] | RejectionCode:
    return PillowInspector().inspect(path, kind=kind, content_type=content_type)


def _opened(path: Path) -> Image.Image:
    return Image.open(BytesIO(path.read_bytes()))


def _variants(path: Path, content_type: str = "image/jpeg") -> dict[Variant, Image.Image]:
    result = _inspect(path, content_type)
    assert not isinstance(result, RejectionCode), result
    return {variant: _opened(file) for variant, file in result.items()}


def _thumb(path: Path, content_type: str = "image/jpeg") -> Image.Image:
    return _variants(path, content_type)[Variant.THUMB_400]


def _close_to(pixel: Any, expected: tuple[int, ...]) -> bool:
    return all(abs(got - wanted) < 40 for got, wanted in zip(pixel, expected, strict=True))


def _red_and_blue() -> Image.Image:
    """Left half red, right half blue."""
    image = Image.new("RGB", (40, 20), RED)
    image.paste(BLUE, (20, 0, 40, 20))
    return image


def test_the_orientation_is_applied(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6  # shown after a quarter turn clockwise
    thumb = _thumb(_file(tmp_path, _red_and_blue(), exif=exif))
    assert thumb.size == (20, 40)
    assert _close_to(thumb.getpixel((10, 5)), RED)
    assert _close_to(thumb.getpixel((10, 35)), BLUE)


def test_no_variant_keeps_exif_or_xmp(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[ExifTags.IFD.GPSInfo] = {1: "N", 2: (4.0, 35.0, 56.0)}
    path = _file(tmp_path, _red_and_blue(), exif=exif, xmp=b"<x:xmpmeta xmlns:x='adobe:ns:meta/'/>")
    assert {"exif", "xmp"} <= _opened(path).info.keys()

    for variant in _variants(path).values():
        assert not {"exif", "xmp"} & variant.info.keys()
        assert not variant.getexif()


@pytest.mark.parametrize(
    ("format", "content_type"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")]
)
def test_the_declared_types_are_accepted(tmp_path: Path, format: str, content_type: str) -> None:
    variants = _variants(_file(tmp_path, _red_and_blue(), format), content_type)
    assert {image.format for image in variants.values()} == {"WEBP"}


def test_a_jpeg_with_several_pictures_is_a_jpeg(tmp_path: Path) -> None:
    path = _file(tmp_path, _red_and_blue(), "MPO", save_all=True, append_images=[_red_and_blue()])
    assert _opened(path).format == "MPO"
    assert _thumb(path).size == (40, 20)


def test_another_real_type_is_a_mismatch(tmp_path: Path) -> None:
    assert _inspect(_file(tmp_path, _red_and_blue(), "PNG")) is RejectionCode.TYPE_MISMATCH


def test_a_text_file_is_undecodable(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_text("this is not a photo", encoding="utf-8")
    assert _inspect(path) is RejectionCode.UNDECODABLE


def test_a_format_outside_the_list_is_undecodable(tmp_path: Path) -> None:
    assert _inspect(_file(tmp_path, _red_and_blue(), "GIF")) is RejectionCode.UNDECODABLE


def test_a_truncated_jpeg_is_undecodable(tmp_path: Path) -> None:
    path = _file(tmp_path, Image.effect_noise((200, 200), 64))
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    assert _inspect(path) is RejectionCode.UNDECODABLE


@pytest.mark.parametrize("size", [(15, 10), (30, 10)], ids=["over_the_limit", "over_twice_the_limit"])
def test_too_many_pixels_are_refused_before_decoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recwarn: pytest.WarningsRecorder, size: tuple[int, int]
) -> None:
    path = _file(tmp_path, Image.new("RGB", size), "PNG")
    monkeypatch.setattr(images, "MAX_PIXELS", 100)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)

    def decode(*args: object) -> None:
        raise AssertionError("decoded")  # the inspector would answer `undecodable`

    monkeypatch.setattr(ImageFile.ImageFile, "load", decode)

    assert _inspect(path, "image/png") is RejectionCode.TOO_MANY_PIXELS
    assert len(recwarn) == 0


@pytest.mark.parametrize(
    ("mode", "color", "format", "mode_out", "pixel"),
    [
        ("CMYK", (0, 255, 255, 0), "JPEG", "RGB", (255, 0, 0)),
        ("P", (255, 0, 0), "PNG", "RGB", (255, 0, 0)),
        ("RGBA", (255, 0, 0, 128), "PNG", "RGBA", (255, 0, 0, 128)),
        ("LA", (128, 128), "PNG", "RGBA", (128, 128, 128, 128)),
        ("L", 128, "PNG", "RGB", (128, 128, 128)),
        ("I;16", 32768, "PNG", "RGB", (128, 128, 128)),
    ],
)
def test_every_colour_mode_works(
    tmp_path: Path, *, mode: str, color: Any, format: str, mode_out: str, pixel: tuple[int, ...]
) -> None:
    path = _file(tmp_path, Image.new(mode, (10, 10), color), format)
    thumb = _thumb(path, f"image/{format.lower()}")
    assert thumb.mode == mode_out
    assert _close_to(thumb.getpixel((5, 5)), pixel)


def test_a_transparent_palette_keeps_its_transparency(tmp_path: Path) -> None:
    image = Image.new("P", (10, 10), 0)
    image.putpalette([255, 0, 0])
    thumb = _thumb(_file(tmp_path, image, "PNG", transparency=0), "image/png")
    assert thumb.convert("RGBA").getchannel("A").getextrema() == (0, 0)


def test_an_rgb_profile_is_kept(tmp_path: Path) -> None:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    thumb = _thumb(_file(tmp_path, _red_and_blue(), icc_profile=profile))
    assert thumb.info.get("icc_profile") == profile


@pytest.mark.parametrize("space", [b"CMYK", b"GRAY"])
def test_a_profile_of_another_colour_space_is_dropped(tmp_path: Path, space: bytes) -> None:
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    profile = srgb[:16] + space + srgb[20:]
    thumb = _thumb(_file(tmp_path, _red_and_blue(), icc_profile=profile))
    assert not thumb.info.get("icc_profile")


def test_a_small_photo_is_not_enlarged(tmp_path: Path) -> None:
    variants = _variants(_file(tmp_path, _red_and_blue()))
    assert {variant: image.size for variant, image in variants.items()} == {
        Variant.DISPLAY_1600: (40, 20),
        Variant.THUMB_400: (40, 20),
    }


def test_a_big_photo_keeps_its_proportions(tmp_path: Path) -> None:
    variants = _variants(_file(tmp_path, Image.new("RGB", (3200, 1600), RED)))
    assert {variant: image.size for variant, image in variants.items()} == {
        Variant.DISPLAY_1600: (1600, 800),
        Variant.THUMB_400: (400, 200),
    }


def test_broken_exif_does_not_refuse_a_photo(tmp_path: Path) -> None:
    path = _file(tmp_path, _red_and_blue(), exif=b"Exif\x00\x00not a TIFF header")
    assert _thumb(path).size == (40, 20)


def test_a_failure_reading_the_orientation_means_no_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _file(tmp_path, _red_and_blue())

    def broken(image: Image.Image) -> Image.Exif:
        raise SyntaxError("broken metadata")

    monkeypatch.setattr(Image.Image, "getexif", broken)
    result = _inspect(path)
    assert not isinstance(result, RejectionCode)


def test_an_avatar_has_one_variant(tmp_path: Path) -> None:
    result = _inspect(_file(tmp_path, Image.new("RGB", (600, 300), RED)), kind=MediaKind.AVATAR)
    assert not isinstance(result, RejectionCode)
    assert {variant: _opened(file).size for variant, file in result.items()} == {Variant.AVATAR_256: (256, 128)}
