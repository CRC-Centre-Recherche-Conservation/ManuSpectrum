"""Private previews of the images deposited in a campaign.

``build`` decodes the staged image once and stores a JPEG of each size in
``SIZES`` under the item's staging prefix (``<item id>-preview-<size>.jpg``),
so the files go with the item. A preview carries no metadata: the orientation
is applied, transparency is flattened on white, and a 16-bit (either byte
order) or floating-point image is stretched between its extrema. An image Pillow cannot read, or one
over its pixel limit (``Image.MAX_IMAGE_PIXELS``), makes no preview and gets
the cause ``image_unreadable``.

The decoded image is the only full-size copy: it is reduced in place of any
other copy (``draft`` for a JPEG, ``reduce`` otherwise, ``exif_transpose`` in
place) to at most ``WORKING`` pixels a side before it is flattened, and both
sizes are made from that reduction.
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
JPEG_QUALITY = 82
DEEP_MODES = ("I;16", "I;16L", "I;16B", "I;16N", "I", "F")


def name_of(item_id, size):
    return f"{item_id}-preview-{size}.jpg"


def _reduced(image):
    """*image* at no more than ``WORKING`` pixels a side, without a second full-size copy of a mode ``reduce`` cannot take."""
    factor = max(image.size) // WORKING
    if factor < 2:
        return image
    if image.mode.startswith("I;16"):
        return image.convert("I").reduce(factor)
    return image.reduce(factor)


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
    ImageOps.exif_transpose(image, in_place=True)
    return _flat(_reduced(image))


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
    item with ``image_unreadable`` and stores nothing.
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
    ):
        logger.info("analyses batch %s: image preview refused", run.id, exc_info=True)
        item.cause = CAUSE
        item.save(update_fields=["cause"])
        return False
    for size, data in stored.items():
        staging.store(run.id, item.id, data, f"preview-{size}.jpg")
    return True


def build_all(run):
    """``build`` for every image of *run* that has no cause yet."""
    for item in run.items.filter(nature="image", cause="").order_by("pk"):
        build(run, item)
