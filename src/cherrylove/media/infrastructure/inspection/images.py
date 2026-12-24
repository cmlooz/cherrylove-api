"""Photo and avatar inspection with Pillow (REQ-F-MEM-09, ADR-007 §3, DEC-068)."""

from __future__ import annotations

import logging
import warnings
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from PIL import ExifTags, Image

from cherrylove.media.domain.asset import MediaKind, RejectionCode
from cherrylove.media.domain.keys import Variant

logger = logging.getLogger("cherrylove.media")

# The default limit of Pillow 13.0.0 (DEC-068).
MAX_PIXELS = 89_478_485

# Side of the square each variant fits in, largest first: each one is resized from the previous one.
VARIANT_BOXES: Mapping[MediaKind, Mapping[Variant, int]] = MappingProxyType(
    {
        MediaKind.PHOTO: MappingProxyType({Variant.DISPLAY_1600: 1600, Variant.THUMB_400: 400}),
        MediaKind.AVATAR: MappingProxyType({Variant.AVATAR_256: 256}),
    }
)

# Nothing outside these formats is ever decoded.
_FORMATS = ("JPEG", "PNG", "WEBP")
# MPO is a JPEG holding several pictures, as some phones write them.
_CONTENT_TYPE_OF: Mapping[str | None, str] = MappingProxyType(
    {"JPEG": "image/jpeg", "MPO": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
)
# How to turn the stored pixels upright, by the value of the EXIF orientation tag.
_UPRIGHT: Mapping[int, Image.Transpose] = MappingProxyType(
    {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_270,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_90,
    }
)


def write_webp(image: Image.Image, box: int, destination: Path) -> None:
    """Shrink `image`, in place, to fit a `box` square and save it as WebP without metadata.

    `image` must be RGB or RGBA. It is never enlarged nor cropped.
    """
    image.thumbnail((box, box), Image.Resampling.LANCZOS)
    profile = image.info.get("icc_profile") or b""
    # A CMYK or grey profile would be wrong for RGB pixels.
    if profile[16:20] != b"RGB ":
        profile = b""
    # EXIF and XMP can carry the GPS position: they are passed empty so none is copied.
    image.save(destination, "WEBP", exif=b"", xmp=b"", icc_profile=profile)


class PillowInspector:
    """`FileInspector` for still images."""

    def inspect(self, source: Path, *, kind: MediaKind, content_type: str) -> Mapping[Variant, Path] | RejectionCode:
        with warnings.catch_warnings():
            # Pillow only warns up to twice its limit; the check below refuses those files.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            try:
                image = Image.open(source, formats=_FORMATS)
            except Image.DecompressionBombError:
                return RejectionCode.TOO_MANY_PIXELS
            except MemoryError:
                raise
            except Exception as error:  # Pillow raises many types on broken files.
                return _undecodable(error)
        # Closed before the folder is removed: Windows cannot delete an open file.
        with image:
            # Only the header has been read so far.
            if image.width * image.height > MAX_PIXELS:
                return RejectionCode.TOO_MANY_PIXELS
            if _CONTENT_TYPE_OF.get(image.format) != content_type:
                return RejectionCode.TYPE_MISMATCH
            try:
                image.load()
            except MemoryError:
                raise
            except Exception as error:
                return _undecodable(error)
            return _write_variants(image, VARIANT_BOXES[kind], source.parent)


def _undecodable(error: Exception) -> RejectionCode:
    # The class name only: the message may quote file data.
    logger.warning("image could not be decoded: %s", type(error).__name__)
    return RejectionCode.UNDECODABLE


def _write_variants(image: Image.Image, boxes: Mapping[Variant, int], folder: Path) -> dict[Variant, Path]:
    turn = _orientation(image)
    prepared = _to_rgb(image if turn is None else image.transpose(turn))
    paths: dict[Variant, Path] = {}
    for variant, box in boxes.items():
        paths[variant] = folder / f"{variant}.webp"
        write_webp(prepared, box, paths[variant])
    return paths


def _orientation(image: Image.Image) -> Image.Transpose | None:
    """Only this tag is read: broken metadata must never refuse a photo that decodes."""
    try:
        return _UPRIGHT.get(image.getexif().get(ExifTags.Base.Orientation, 1))
    except Exception:
        return None


def _to_rgb(image: Image.Image) -> Image.Image:
    """RGB, or RGBA when the image has transparency."""
    if image.mode.startswith("I;16"):
        # A plain conversion clips 16-bit greys to white: scale them down to 8 bits first.
        image = image.point(_to_8_bits).convert("L")
        image.info.pop("transparency", None)  # a 16-bit value, meaningless after scaling
    mode = "RGBA" if image.has_transparency_data else "RGB"
    # `convert` copies even when the mode is already right.
    return image if image.mode == mode else image.convert(mode)


def _to_8_bits(value: Image.ImagePointTransform) -> Image.ImagePointTransform:
    return value * (1 / 256)
