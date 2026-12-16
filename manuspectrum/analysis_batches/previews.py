"""Private previews of the images deposited in a campaign.

``build`` decodes the staged image once and stores a JPEG of each size in
``SIZES`` under the item's staging prefix (``<item id>-preview-<size>.jpg``),
so the files go with the item. A preview carries no metadata: the orientation
is applied, transparency is flattened on white, and a 16-bit (either byte
order) or floating-point image is stretched between its extrema. An image Pillow cannot read, or one
over its pixel limit (``Image.MAX_IMAGE_PIXELS``), makes no preview and gets
the cause ``image_unreadable``.

The decoded image is the only full-size copy: it is reduced (``draft`` for a
JPEG, ``reduce`` or, for the modes ``reduce`` cannot take, a box ``resize``)
to at most ``WORKING`` pixels a side before it is turned upright and
flattened, and both sizes are made from that reduction.

A 32-bit floating-point image whose values leave 0 to 1 gets the cause
``image_float_range``: the image server answers its ``info.json`` and fails on
every tile.
"""

import io
import logging
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from manuspectrum.measurement_files import staging

logger = logging.getLogger(__name__)

SIZES = (256, 1024)
WORKING = 2048
"""Longest side, in pixels, the full-size decode is reduced to before it is flattened."""
CAUSE = "image_unreadable"
FLOAT_CAUSE = "image_float_range"
JPEG_QUALITY = 82
DEEP_MODES = ("I;16", "I;16L", "I;16B", "I;16N", "I", "F")


def name_of(item_id, size):
    return f"{item_id}-preview-{size}.jpg"


class FloatRange(ValueError):
    """A floating-point image whose values are not all in 0 to 1."""


def _reduced(image):
    """*image* at no more than ``WORKING`` pixels a side, without a full-size copy in another mode."""
    factor = max(image.size) // WORKING
    if factor < 2:
        return image
    if image.mode.startswith("I;16") or image.mode in ("P", "PA", "1"):
        width, height = image.size
        return image.resize(
            (max(width // factor, 1), max(height // factor, 1)), Image.BOX
        )
    return image.reduce(factor)


def _upright(reduced, original):
    """*reduced* turned the way the EXIF orientation of *original* says (a reduction keeps no tag of a TIFF)."""
    exif = original.getexif()
    if exif.get(0x0112, 1) in range(2, 9):
        if reduced is not original:
            reduced.info["exif"] = exif.tobytes()
        ImageOps.exif_transpose(reduced, in_place=True)
    return reduced


def _flat(image):
    """*image* as 8-bit RGB: transparency on white, deep modes stretched."""
    if image.mode.startswith("I;16"):
        image = image.convert("I")
    if image.mode in DEEP_MODES:
        low, high = image.getextrema()
        scale = 255.0 / (high - low) if high > low else 0.0
        image = image.point(lambda value: value * scale - low * scale).convert("L")
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        base = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(base, rgba).convert("RGB")
    return image.convert("RGB")


def _decode(handle):
    """The first frame of the image in *handle*, upright, reduced and flat; raises on an unreadable or oversized one."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        image = Image.open(handle)
        width, height = image.size
        if width * height > Image.MAX_IMAGE_PIXELS:
            raise Image.DecompressionBombError(f"{width}x{height}")
        image.draft("RGB", (WORKING, WORKING))
        image.load()
    if image.mode == "F":
        low, high = image.getextrema()
        if not (0 <= low and high <= 1):
            raise FloatRange(f"{low}..{high}")
    return _flat(_upright(_reduced(image), image))


def _jpeg(image, size):
    image = image.copy()
    image.thumbnail((size, size))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def _present(run_id, item_id):
    return all(
        (staging.run_dir(run_id) / name_of(item_id, size)).exists() for size in SIZES
    )


def build(run, item):
    """Store the previews of *item*; returns whether it has them.

    An item that already has every size is left alone. A failure marks the
    item with ``image_unreadable`` (``image_float_range`` for a float image out
    of range) and stores nothing.
    """
    if _present(run.id, item.id):
        return True
    try:
        with staging.open_stream(run.id, item.staged_name) as handle:
            image = _decode(handle)
        stored = {size: _jpeg(image, size) for size in SIZES}
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        MemoryError,
    ) as failure:
        logger.info("analyses batch %s: image preview refused", run.id, exc_info=True)
        item.cause = FLOAT_CAUSE if isinstance(failure, FloatRange) else CAUSE
        item.save(update_fields=["cause"])
        return False
    for size, data in stored.items():
        staging.store(run.id, item.id, data, f"preview-{size}.jpg")
    return True


def build_all(run):
    """``build`` for every image of *run* that has no cause yet."""
    for item in run.items.filter(nature="image", cause="").order_by("pk"):
        build(run, item)
