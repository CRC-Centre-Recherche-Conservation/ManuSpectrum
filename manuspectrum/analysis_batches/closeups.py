"""The macro/micro views of an analysis: what the Analysis' micro-imaging card accepts, and whether an image fits.

The limits are the card's own (``utils/card_limits.py``); the suffixes fall
back to ``DEFAULT_SUFFIXES`` when the widget lists none.
"""

import os
from dataclasses import replace

from manuspectrum.utils import card_limits

VIEW_ROLE = "micro"
DEFAULT_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp")
"""The suffixes taken when the widget lists none."""

REASON_FORMAT = "closeup_format"
REASON_SIZE = "closeup_too_large"
REASON_COUNT = "closeup_too_many"


Limits = card_limits.Limits


def limits() -> Limits:
    """The ``Limits`` of the micro-imaging card, read from the database at each call; ``DEFAULT_SUFFIXES`` when the widget lists none."""
    found = card_limits.card_limits(VIEW_ROLE)
    return replace(found, suffixes=found.suffixes or DEFAULT_SUFFIXES)


def formats(found: Limits):
    """The suffixes of *found* without the dot, upper case, in the card's order."""
    return [suffix.lstrip(".").upper() for suffix in found.suffixes]


def refusal(found: Limits, item, held=0):
    """The reason code when *item* cannot be a view, else ``None``.

    *held* is how many views the analysis already carries or is given before it.
    """
    if os.path.splitext(item.source_name)[1].lower() not in found.suffixes:
        return REASON_FORMAT
    if found.max_bytes is not None and item.size > found.max_bytes:
        return REASON_SIZE
    if found.max_files is not None and held >= found.max_files:
        return REASON_COUNT
    return None
