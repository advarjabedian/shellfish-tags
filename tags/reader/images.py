"""Preparing a tag photo for the reader.

Phone photos arrive sideways (the rotation lives in EXIF), far larger than the model needs, and
sometimes in a format the API does not take. Everything is turned upright and re-saved as a JPEG
no longer than MAX_EDGE on its long side. 2,048 px keeps handwriting on a tag legible; it is a
judgement call to revisit with the accuracy test, not a measured optimum.
"""

import io

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_EDGE = 2048
JPEG_QUALITY = 90
# A decompression-bomb guard well above any phone camera (about 100 megapixels).
Image.MAX_IMAGE_PIXELS = 120_000_000


class NotAnImage(ValueError):
    """The upload could not be opened as a picture."""


def prepare(data):
    """Raw upload bytes -> (jpeg_bytes, width, height). Raises NotAnImage."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            img.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            return out.getvalue(), img.width, img.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise NotAnImage(
            "That file could not be opened as a photo. Use a JPEG or PNG "
            "(on an iPhone, choose 'Most Compatible' under Settings > Camera > Formats)."
        ) from exc
