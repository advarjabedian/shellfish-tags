"""Preparing a tag photo for the reader.

Phone photos arrive sideways (the rotation lives in EXIF), far larger than the model needs, and
sometimes in a format the API does not take. Everything is turned upright and re-saved as a JPEG
no longer than MAX_EDGE on its long side. 2,048 px keeps handwriting on a tag legible; it is a
judgement call to revisit with the accuracy test, not a measured optimum.

Uploads come from strangers (the free scans need no sign-in), so a picture is sized up from its
header before any pixels are decoded: a small file can declare an enormous image, and decoding
it would take the server's memory with it.
"""

import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_EDGE = 2048
JPEG_QUALITY = 90
# Above any phone camera (the largest are about 48 megapixels). Checked from the header, before
# decoding; Pillow's own guard is set to the same figure and its warning is made an error.
MAX_PIXELS = 50_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
# Only the formats phones and screenshots produce. (MPO, a JPEG with a second picture in it, is
# opened by the JPEG reader, so "JPEG" covers it.)
FORMATS = ["JPEG", "PNG", "WEBP"]


class NotAnImage(ValueError):
    """The upload could not be opened as a picture."""


def prepare(data):
    """Raw upload bytes -> (jpeg_bytes, width, height). Raises NotAnImage."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=FORMATS) as img:
                if img.width * img.height > MAX_PIXELS:
                    raise NotAnImage("That picture is too large. Use a photo straight from a phone camera.")
                # JPEGs can be decoded at a reduced scale (no smaller than MAX_EDGE), which keeps a
                # large phone photo from being held in memory at full size. Other formats ignore it.
                img.draft(None, (MAX_EDGE, MAX_EDGE))
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
                out = io.BytesIO()
                img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
                return out.getvalue(), img.width, img.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise NotAnImage(
            "That file could not be opened as a photo. Use a JPEG or PNG "
            "(on an iPhone, choose 'Most Compatible' under Settings > Camera > Formats)."
        ) from exc
